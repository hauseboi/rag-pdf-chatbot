"""
scraper.py — Multi-layer PDF escalation downloader and domain-specific handlers.

Layers:
  Layer 0 — Direct HTTP request
  Layer 2 — BeautifulSoup HTML parsing for embedded PDF links
  Layer 3 — Domain-specific handlers (e.g. Playwright for LG)
"""

import asyncio
from urllib.parse import urlparse, urljoin
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup
from fastapi import HTTPException
from playwright.async_api import async_playwright


# ── robots.txt compliance ─────────────────────────────────────────────────────

def is_compliant(url: str, user_agent: str = "*") -> bool:
    """Return True if *user_agent* is allowed to fetch *url* per robots.txt."""
    try:
        parsed_url = urlparse(url)
        robots_url = f"{parsed_url.scheme}://{parsed_url.netloc}/robots.txt"
        resp = requests.get(robots_url, timeout=3)
        if resp.status_code == 200:
            rp = RobotFileParser()
            rp.parse(resp.text.splitlines())
            return rp.can_fetch(user_agent, url)
        return True
    except Exception as e:
        print(f"Robots.txt check failed or missing for {url}, assuming compliant. Error: {e}")
        return True


# ── Human-verification (CAPTCHA / Cloudflare) detection ──────────────────────

def check_human_verification(content: str, status_code: int, headers: dict) -> bool:
    """Return True if the response looks like a CAPTCHA / bot-challenge page."""
    content_lower = content.lower()
    if status_code in (403, 503):
        if "cloudflare" in content_lower or "captcha" in content_lower or "challenge" in content_lower:
            return True
        if headers.get("Server", "").lower() == "cloudflare":
            return True
    return False


# ── Low-level async HTTP helpers ──────────────────────────────────────────────

async def fetch_async(url: str, headers: dict, timeout: int = 15):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None, lambda: requests.get(url, headers=headers, timeout=timeout)
    )


async def fetch_pdf_if_valid(pdf_link: str, headers: dict) -> bytes | None:
    """Fetch *pdf_link* and return its bytes only if the response is a real PDF."""
    try:
        pdf_resp = await fetch_async(pdf_link, headers)
        if pdf_resp.status_code == 200 and "application/pdf" in pdf_resp.headers.get(
            "Content-Type", ""
        ).lower():
            return pdf_resp.content
    except Exception:
        pass
    return None


# ── Domain-handler registry ───────────────────────────────────────────────────

DOMAIN_HANDLERS: dict = {}


def register_handler(domain: str):
    """Decorator — registers a domain-specific async download handler."""
    def decorator(func):
        DOMAIN_HANDLERS[domain] = func
        return func
    return decorator


# ── LG Playwright handler ─────────────────────────────────────────────────────

@register_handler("lg.com")
async def handle_lg_playwright(url: str, headers: dict) -> bytes | None:
    """
    LG-specific download using Playwright.
    Flow: navigate → switch to "Manuals & Software" tab
          → click Owner's Manual card → capture download.
    """
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page(user_agent=headers.get("User-Agent", "Mozilla/5.0"))

            print(" Navigating to LG page...")
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(2000)

            print(" Locating 'Manuals & Software' tab...")
            manuals_tab = page.locator('button[role="tab"]:has-text("Manuals")')
            await manuals_tab.scroll_into_view_if_needed()
            await page.wait_for_timeout(300)

            print(" Clicking 'Manuals & Software' tab...")
            await manuals_tab.click()

            panel = page.locator("#simple-tabpanel-1")
            await panel.wait_for(state="visible", timeout=10000)
            print(" Manuals panel is visible.")

            print(" Looking for 'Owner's Manual' card inside panel...")
            card = panel.locator('.MuiCard-root:has-text("Owner\'s Manual")').first
            await card.wait_for(state="visible", timeout=10000)
            await card.scroll_into_view_if_needed()
            await page.wait_for_timeout(300)

            print(" Clicking card and waiting for download...")
            async with page.expect_download(timeout=30000) as download_info:
                await card.click(force=True)

            download = await download_info.value
            print(f" Download captured: {download.suggested_filename}")

            path = await download.path()
            if not path:
                await browser.close()
                return None

            with open(path, "rb") as f:
                pdf_bytes = f.read()

            await browser.close()
            return pdf_bytes

    except Exception as e:
        print(f" LG Playwright handler FAILED: {e}")
        return None


# ── Escalation orchestrator ───────────────────────────────────────────────────

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,image/apng,*/*;q=0.8,"
        "application/signed-exchange;v=b3;q=0.7"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}


async def escalated_pdf_download(url: str):
    """
    Async generator that yields progress/success/error dicts while attempting
    to download a PDF through multiple escalation layers.

    Yields:
        {"status": "progress", "layer": int, "message": str}
        {"status": "success",  "content": bytes}

    Raises:
        HTTPException(403) — robots.txt blocked or CAPTCHA detected
        HTTPException(404) — all layers exhausted
    """
    # ── Compliance check ───────────────────────────────────────────────────────
    loop = asyncio.get_event_loop()
    compliant = await loop.run_in_executor(None, is_compliant, url)
    if not compliant:
        raise HTTPException(
            status_code=403,
            detail={"message": "Scraping this URL is blocked by robots.txt compliance.", "url": url},
        )

    headers = _DEFAULT_HEADERS.copy()

    # ── Layer 0: Direct HTTP request ──────────────────────────────────────────
    yield {"status": "progress", "layer": 0, "message": "Trying Layer 0: Direct request"}
    try:
        resp = await fetch_async(url, headers)

        if resp.status_code == 200 and "application/pdf" in resp.headers.get(
            "Content-Type", ""
        ).lower():
            yield {"status": "success", "content": resp.content}
            return

        if check_human_verification(resp.text, resp.status_code, dict(resp.headers)):
            raise HTTPException(
                status_code=403,
                detail={"message": "Human verification detected. Manual assist required.", "url": url},
            )

        # ── Layer 2: BeautifulSoup — parse HTML for embedded PDF links ────────
        yield {"status": "progress", "layer": 2, "message": "Trying Layer 2: Parsing HTML structure"}
        if resp.status_code == 200 and "text/html" in resp.headers.get("Content-Type", "").lower():
            soup = BeautifulSoup(resp.content, "html.parser")
            pdf_links = list({
                urljoin(url, a.get("href"))
                for a in soup.find_all("a", href=True)
                if a.get("href") and (
                    a["href"].lower().endswith(".pdf") or "pdf" in a["href"].lower()
                )
            })

            if pdf_links:
                yield {
                    "status": "progress",
                    "layer": 2,
                    "message": f"Found {len(pdf_links)} PDF links. Finding the most comprehensive one...",
                }
                tasks = [fetch_pdf_if_valid(link, headers) for link in pdf_links[:15]]
                results = await asyncio.gather(*tasks)

                best_content: bytes | None = None
                best_size = -1
                for content in results:
                    if content and len(content) > best_size:
                        best_size = len(content)
                        best_content = content

                if best_content:
                    yield {"status": "success", "content": best_content}
                    return

    except requests.RequestException:
        pass

    # ── Layer 3: Domain-specific handler ──────────────────────────────────────
    parsed = urlparse(url)
    domain = parsed.netloc.lower().removeprefix("www.")

    if domain in DOMAIN_HANDLERS:
        yield {"status": "progress", "layer": 3, "message": f"Trying domain-specific handler for {domain}"}
        pdf_bytes = await DOMAIN_HANDLERS[domain](url, headers)
        if pdf_bytes:
            yield {"status": "success", "content": pdf_bytes}
            return
        yield {"status": "progress", "layer": 3, "message": f"Domain-specific handler for {domain} failed"}

    # ── All layers exhausted ──────────────────────────────────────────────────
    raise HTTPException(
        status_code=404,
        detail={"message": "Could not extract PDF automatically. Manual assist required.", "url": url},
    )
