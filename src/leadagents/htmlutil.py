"""HTML -> text/links helpers (selectolax)."""
from __future__ import annotations

import re
from typing import NamedTuple
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .normalize import registered_domain

_DROP = ("script", "style", "noscript", "svg", "template", "iframe")
_NEXT_TEXT = {"next", "next page", "next »", "next >", "›", "»", ">", "next ›", "older"}


class Link(NamedTuple):
    text: str
    href: str


def _tree(html: str) -> HTMLParser:
    return HTMLParser(html or "")


def _join(base_url: str, href: str) -> str:
    """urljoin that returns '' for malformed links (bad IPv6 bracket or port) instead of raising."""
    try:
        url = urljoin(base_url, href)
        _ = urlsplit(url).port
    except ValueError:
        return ""
    return url


def visible_text(html: str, max_chars: int | None = None) -> str:
    """Readable page text, one block per line, scripts/styles removed. Keeps header/footer text
    (contact details usually live there)."""
    tree = _tree(html)
    for sel in _DROP:
        for node in tree.css(sel):
            node.decompose()
    root = tree.body or tree.root
    raw = root.text(separator="\n", strip=True) if root is not None else ""
    lines = (re.sub(r"[ \t ]+", " ", ln).strip() for ln in raw.splitlines())
    out = "\n".join(ln for ln in lines if ln)
    return out[:max_chars] if max_chars else out


def page_title(html: str) -> str:
    node = _tree(html).css_first("title")
    return re.sub(r"\s+", " ", node.text(strip=True)) if node else ""


def extract_links(html: str, base_url: str) -> list[Link]:
    """All anchors with absolute hrefs. mailto:/tel: are kept as-is. Duplicates removed."""
    out: list[Link] = []
    seen: set[tuple[str, str]] = set()
    for a in _tree(html).css("a[href]"):
        href = (a.attributes.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:")):
            continue
        absolute = href if href.lower().startswith(("mailto:", "tel:")) else _join(base_url, href)
        if not absolute:
            continue
        text = re.sub(r"\s+", " ", a.text(strip=True) or "")
        key = (absolute, text)
        if key in seen:
            continue
        seen.add(key)
        out.append(Link(text, absolute))
    return out


def mailto_hrefs(links: list[Link]) -> list[str]:
    return [ln.href for ln in links if ln.href.lower().startswith("mailto:")]


def tel_hrefs(links: list[Link]) -> list[str]:
    return [ln.href for ln in links if ln.href.lower().startswith("tel:")]


def next_page_link(html: str, base_url: str) -> str | None:
    tree = _tree(html)
    node = tree.css_first('a[rel~="next"]') or tree.css_first('link[rel="next"]')
    if node is not None and node.attributes.get("href"):
        return _join(base_url, node.attributes["href"])
    for a in tree.css("a[href]"):
        if re.sub(r"\s+", " ", a.text(strip=True) or "").lower() in _NEXT_TEXT:
            return _join(base_url, a.attributes.get("href") or "") or None
    return None


def chunk_text(text: str, size: int, max_chunks: int = 3) -> list[str]:
    """Split on line boundaries into <= max_chunks pieces of about `size` chars."""
    chunks: list[str] = []
    cur: list[str] = []
    n = 0
    for line in text.splitlines():
        if n + len(line) + 1 > size and cur:
            chunks.append("\n".join(cur))
            cur, n = [], 0
            if len(chunks) >= max_chunks:
                return chunks
        cur.append(line[:size])
        n += len(line) + 1
    if cur and len(chunks) < max_chunks:
        chunks.append("\n".join(cur))
    return chunks


_MEMBER_RE = re.compile(r"member|directory|associate|our[- ]?companies|manufacturers[- ]?list|list[- ]of|"
                        r"participants|exhibitors|who[- ]?we[- ]?are[- ]?members", re.I)
_MEMBER_SKIP = re.compile(r"login|log-in|sign[- ]?in|register|join|apply|renew|benefit|become|how[- ]to|"
                          r"contact|about|news|event|gallery|privacy|terms|facebook|twitter|linkedin|instagram|youtube", re.I)


def member_links(html: str, base_url: str, limit: int = 4) -> list[str]:
    """Same-site links that look like a member/company list (association sites usually keep the
    list one click away from the home page). Best matches first."""
    base = registered_domain(base_url)
    scored: list[tuple[int, str]] = []
    seen: set[str] = {base_url.rstrip("/")}
    for ln in extract_links(html, base_url):
        if not ln.href.lower().startswith("http") or registered_domain(ln.href) != base:
            continue
        key = ln.href.split("#")[0].rstrip("/")
        if key in seen:
            continue
        label, path = ln.text, ln.href
        if _MEMBER_SKIP.search(label) or _MEMBER_SKIP.search(ln.href) or not (_MEMBER_RE.search(label) or _MEMBER_RE.search(path)):
            continue
        seen.add(key)
        scored.append((2 if _MEMBER_RE.search(label) else 1, ln.href))
    scored.sort(key=lambda t: -t[0])
    return [u for _, u in scored[:limit]]
