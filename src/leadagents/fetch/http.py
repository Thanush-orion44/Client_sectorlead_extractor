"""Polite page fetcher: robots.txt, per-domain delay, retries, size cap, honest user-agent."""
from __future__ import annotations

import logging
import time
import urllib.robotparser as robotparser
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from ..htmlutil import visible_text
from ..normalize import registered_domain

log = logging.getLogger(__name__)


PDF_MAX_BYTES = 15_000_000
PDF_MAX_PAGES = 60


def pdf_to_html(data: bytes) -> str:
    """Text of a PDF (member lists, directories) wrapped as minimal HTML so the normal pipeline can read it.
    Returns '' for scanned/image-only PDFs (no OCR) or unreadable files."""
    import html as _html
    import io

    try:
        from pypdf import PdfReader
    except ImportError:
        return "PYPDF_MISSING"
    try:
        reader = PdfReader(io.BytesIO(data))
        parts = []
        for page in reader.pages[:PDF_MAX_PAGES]:
            parts.append(page.extract_text() or "")
    except Exception as e:  # noqa: BLE001 - any parser failure just means "no text"
        log.info("pdf unreadable: %s", e)
        return ""
    text = "\n".join(parts).strip()
    if len(text) < 80:
        return ""
    return "<html><body><pre>" + _html.escape(text) + "</pre></body></html>"


@dataclass
class FetchResult:
    url: str
    final_url: str = ""
    status: int = 0
    html: str = ""
    ok: bool = False
    error: str = ""
    skipped: str = ""  # robots_disallow | non_html | bad_scheme | pdf_no_text


class Fetcher:
    def __init__(self, cfg, directory_domains=(), directory_delay: float = 3.0,
                 client: httpx.Client | None = None, sleep=time.sleep, clock=time.monotonic):
        self.cfg = cfg
        self.dir_domains = set(directory_domains)
        self.dir_delay = directory_delay
        self._sleep = sleep
        self._clock = clock
        self._last: dict[str, float] = {}
        self._robots: dict[str, robotparser.RobotFileParser] = {}
        self.client = client or httpx.Client(follow_redirects=True)
        self._headers = {"User-Agent": cfg.user_agent, "Accept-Language": "en-IN,en;q=0.9"}
        self.requests = 0

    # ---- politeness ------------------------------------------------------
    def _wait(self, domain: str) -> None:
        delay = self.dir_delay if domain in self.dir_domains else self.cfg.per_domain_delay_s
        last = self._last.get(domain)
        if last is not None:
            gap = self._clock() - last
            if gap < delay:
                self._sleep(delay - gap)
        self._last[domain] = self._clock()

    def _robots_ok(self, url: str) -> bool:
        if not self.cfg.respect_robots:
            return True
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        parser = self._robots.get(origin)
        if parser is None:
            parser = robotparser.RobotFileParser()
            try:
                r = self.client.get(origin + "/robots.txt", headers=self._headers, timeout=10)
                parser.parse(r.text.splitlines() if r.status_code == 200 else [])
            except Exception:
                parser.parse([])
            parser.modified()  # without this, can_fetch() returns False for every URL
            self._robots[origin] = parser
        return parser.can_fetch(self.cfg.user_agent, url)

    # ---- fetching --------------------------------------------------------
    def get(self, url: str, render_if_thin: bool = False) -> FetchResult:
        if not url.lower().startswith(("http://", "https://")):
            return FetchResult(url, skipped="bad_scheme")
        domain = registered_domain(url)
        if not self._robots_ok(url):
            log.info("robots.txt disallows %s", url)
            return FetchResult(url, skipped="robots_disallow")

        last_err = ""
        for attempt in range(self.cfg.max_retries + 1):
            self._wait(domain)
            try:
                self.requests += 1
                with self.client.stream("GET", url, headers=self._headers, timeout=self.cfg.timeout_s) as r:
                    status = r.status_code
                    if status in (429, 500, 502, 503, 504) and attempt < self.cfg.max_retries:
                        last_err = f"http_{status}"
                        self._sleep(2 * (attempt + 1))
                        continue
                    if status >= 400:
                        return FetchResult(url, str(r.url), status, error=f"http_{status}")
                    ctype = r.headers.get("content-type", "").lower()
                    is_pdf = "pdf" in ctype or urlsplit(str(r.url)).path.lower().endswith(".pdf")
                    if ctype and not is_pdf and not any(t in ctype for t in ("html", "xml", "text")):
                        return FetchResult(url, str(r.url), status, skipped="non_html")
                    cap = max(self.cfg.max_bytes, PDF_MAX_BYTES) if is_pdf else self.cfg.max_bytes
                    body = bytearray()
                    for chunk in r.iter_bytes():
                        body.extend(chunk)
                        if len(body) > cap:
                            break
                    if is_pdf:
                        html = pdf_to_html(bytes(body))
                        if html == "PYPDF_MISSING":
                            return FetchResult(url, str(r.url), status, skipped="pdf_needs_pypdf: run pip install pypdf")
                        if not html:
                            return FetchResult(url, str(r.url), status, skipped="pdf_no_text")
                    else:
                        try:
                            html = bytes(body).decode(r.encoding or "utf-8", errors="replace")
                        except LookupError:                 # server declared a charset that does not exist
                            html = bytes(body).decode("utf-8", errors="replace")
                    result = FetchResult(url, str(r.url), status, html, ok=True)
            except httpx.InvalidURL as e:
                return FetchResult(url, error=f"invalid_url: {e}")
            except httpx.HTTPError as e:
                last_err = f"{type(e).__name__}: {e}"
                self._sleep(2 * (attempt + 1))
                continue
            if render_if_thin and self.cfg.use_browser_fallback and len(visible_text(result.html)) < 400:
                rendered = self._render(url)
                if rendered:
                    result.html = rendered
            return result
        return FetchResult(url, error=last_err or "failed")

    def _render(self, url: str) -> str:
        from .browser import render  # lazy: playwright is optional
        try:
            return render(url, self.cfg.user_agent, self.cfg.timeout_s)
        except Exception as e:
            log.warning("browser render failed for %s: %s", url, e)
            return ""
