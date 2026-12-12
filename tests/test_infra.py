import httpx
import pytest

from leadagents.config import FetchConfig, LLMConfig
from leadagents.fetch import Fetcher
from leadagents.llm.base import LLMClient, LLMError, QuotaExhausted, parse_json_text, post_json
from leadagents.output.backends import CsvBackend, _merge_approvals
from leadagents.output.rows import SOURCE_COLS, parse_decision
from pydantic import BaseModel


class Out(BaseModel):
    x: int


def test_parse_json_text_tolerates_fences_and_chatter():
    assert parse_json_text('```json\n{"a":1}\n```') == {"a": 1}
    assert parse_json_text('Sure! {"a": [1,2]} hope that helps') == {"a": [1, 2]}
    with pytest.raises(LLMError):
        parse_json_text("no json here")


class Scripted(LLMClient):
    def __init__(self, replies):
        super().__init__(LLMConfig(requests_per_minute=600), sleep=lambda s: None)
        self.replies = list(replies)

    def _raw(self, system, prompt):
        return self.replies.pop(0)


def test_complete_json_repairs_once_then_fails():
    assert Scripted(["garbage", '{"x": 2}']).complete_json("s", "p", Out).x == 2
    with pytest.raises(LLMError):
        Scripted(["garbage", "still garbage"]).complete_json("s", "p", Out)


def test_throttle_spaces_calls():
    sleeps, t = [], [0.0]
    c = Scripted(['{"x":1}', '{"x":1}'])
    c.cfg = LLMConfig(requests_per_minute=6)       # 10s gap
    c._min_interval = 10.0
    c._sleep, c._clock = sleeps.append, lambda: t[0]
    c.complete_json("s", "p", Out)
    t[0] = 3.0
    c.complete_json("s", "p", Out)
    assert sleeps == [7.0]


def test_post_json_backoff_then_quota(monkeypatch):
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(1)
        return httpx.Response(429, text="slow down", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    with pytest.raises(QuotaExhausted):
        post_json("https://x", {}, {}, 5, 2, sleep=lambda s: None)
    assert len(calls) == 3


def test_post_json_client_error_is_llmerror(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(
        400, text="bad", request=httpx.Request("POST", "https://x")))
    with pytest.raises(LLMError):
        post_json("https://x", {}, {}, 5, 2, sleep=lambda s: None)


def _fetcher(handler, **cfg):
    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    c = FetchConfig(per_domain_delay_s=1.0, max_retries=1, **cfg)
    return Fetcher(c, directory_domains=["indiamart.com"], directory_delay=3.0, client=client,
                   sleep=lambda s: slept.append(s), clock=lambda: clock[0])


slept: list = []
clock = [100.0]


def test_fetcher_robots_and_delay():
    slept.clear()

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private")
        return httpx.Response(200, text="<html><body>hello</body></html>", headers={"content-type": "text/html"})

    f = _fetcher(handler)
    assert f.get("https://a.in/private/x").skipped == "robots_disallow"
    r1 = f.get("https://a.in/one")
    assert r1.ok and "hello" in r1.html
    f.get("https://a.in/two")                        # same domain, no time passed -> must wait
    assert slept and slept[-1] == pytest.approx(1.0)


def test_fetcher_directory_uses_longer_delay_and_non_html_skipped():
    slept.clear()
    clock[0] = 500.0

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if req.url.path.endswith(".pdf"):
            return httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"})
        if req.url.path.endswith(".zip"):
            return httpx.Response(200, content=b"PK", headers={"content-type": "application/zip"})
        return httpx.Response(200, text="<p>x</p>", headers={"content-type": "text/html"})

    f = _fetcher(handler)
    f.get("https://dir.indiamart.com/a")
    f.get("https://dir.indiamart.com/b")
    assert slept[-1] == pytest.approx(3.0)
    assert f.get("https://a.in/file.pdf").skipped == "pdf_no_text"      # PDFs are read; this one has no text
    assert f.get("https://a.in/file.zip").skipped == "non_html"


def test_fetcher_retries_then_reports_error():
    attempts = []

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        attempts.append(1)
        return httpx.Response(503)

    r = _fetcher(handler).get("https://b.in/x")
    assert not r.ok and len(attempts) == 2


def test_approvals_survive_reexport_and_parse():
    existing = {5: "Y"}
    row = ["" if c != "id" else 5 for c in SOURCE_COLS]
    assert _merge_approvals(existing, [row])[0][0] == "Y"
    assert [parse_decision(v) for v in ("Y", "yes", "TRUE", "n", "No", "", "maybe")] == \
        ["approve", "approve", "approve", "reject", "reject", None, None]


def test_csv_backend_roundtrip(tmp_path):
    b = CsvBackend(tmp_path)
    row = ["", 7, "https://x.in", "x.in", "association", 0.8, "r", "t", 1, "s", "st"]
    b.write_sources([row])
    text = b.sources_path.read_text(encoding="utf-8-sig").replace(",7,", ",7,", 1)
    lines = text.splitlines()
    lines[1] = "Y" + lines[1]
    b.sources_path.write_text("\n".join(lines), encoding="utf-8-sig")
    assert b.read_approvals() == {7: "approve"}
