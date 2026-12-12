"""Optional JS-rendering fallback. Install with: pip install -e ".[browser]" && playwright install chromium

Only used when fetch.use_browser_fallback is true and a page has almost no visible text.
"""
from __future__ import annotations


def render(url: str, user_agent: str, timeout_s: int = 20) -> str:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_context(user_agent=user_agent).new_page()
            page.goto(url, wait_until="networkidle", timeout=timeout_s * 1000)
            return page.content()
        finally:
            browser.close()
