"""
search.py — Web search via Firecrawl and URL legitimacy filtering.
"""

import os
from typing import List

import tldextract
from firecrawl import Firecrawl

from config import TRUSTED_HUBS

firecrawl = Firecrawl(api_key=os.getenv("FIRECRAWL_API_KEY"))


# ── Legitimacy filter ─────────────────────────────────────────────────────────

def is_legit(url: str, user_query: str) -> bool:
    """
    Return True if *url* looks like an official manufacturer or trusted
    manual-hub page relevant to *user_query*.
    """
    url = url.lower()
    extract = tldextract.extract(url)
    domain = extract.domain
    tld = extract.suffix
    host = extract.registered_domain

    BANNED_TLDS = {
        "xyz", "cc", "top", "click", "download", "space", "biz", "info",
        "online", "site", "tech", "live", "zip", "mov",
    }
    if tld in BANNED_TLDS:
        return False

    if any(hub in host for hub in TRUSTED_HUBS):
        return True

    irrelevant_keywords = {"manual", "guide", "user", "pdf", "owners", "download", "support"}

    # FIX: allow len >= 2 so short brands like 'lg' and 'hp' match; also do NOT
    # exclude the domain itself — that broke official brand domain matches.
    query_words = [
        word.strip(".,!?()-_")
        for word in user_query.lower().split()
        if len(word) >= 2 and word not in irrelevant_keywords
    ]

    if domain in query_words:
        return True

    for brand in query_words:
        if len(brand) > 2 and brand in domain:
            if any(ext in domain for ext in irrelevant_keywords):
                print(f"Blocked brand-jacking attempt: {url}")
                return False
            return True
        elif len(brand) <= 2 and brand == domain:  # exact match for 2-letter brands
            return True

    return False


# ── Dummy fallback ────────────────────────────────────────────────────────────

def dummy_results(query: str) -> List[dict]:
    """Return a placeholder result list when no search API is available."""
    return [{"title": "Dummy Default Setup Guide", "url": "https://example.com", "domain": "example.com"}]


# ── Firecrawl search ──────────────────────────────────────────────────────────

def search_firecrawl(query: str) -> List[dict]:
    """
    Search for manual/support pages via Firecrawl and return only legitimate
    results filtered by *is_legit*.
    """
    if not firecrawl:
        return dummy_results(query)

    try:
        raw = firecrawl.search(
            query=f"{query} manual OR support OR guide",
            limit=10,
        )

        # Debug: print raw.web structure
        print(f"raw.web type: {type(raw.web)}")
        print(f"raw.web: {raw.web}")

        # Unwrap the response — could be SearchWebData, list, or dict
        items = []
        if hasattr(raw, "web"):
            web_data = raw.web
            if hasattr(web_data, "results"):
                items = web_data.results
            elif isinstance(web_data, list):
                items = web_data
            elif isinstance(web_data, dict):
                items = web_data.get("results", [])

        # Fallback to 'data' attribute
        if not items and hasattr(raw, "data"):
            data_attr = raw.data
            if hasattr(data_attr, "results"):
                items = data_attr.results
            elif isinstance(data_attr, list):
                items = data_attr
            elif isinstance(data_attr, dict):
                items = data_attr.get("results", [])

        if not items:
            print("No items found in web or data – returning dummy")
            return dummy_results(query)

        filtered = []
        for item in items:
            if hasattr(item, "get"):
                link = item.get("url")
                title = item.get("title", "Unknown")
            else:
                link = getattr(item, "url", None)
                title = getattr(item, "title", "Unknown")

            if not link:
                continue

            domain = tldextract.extract(link).registered_domain

            if is_legit(link, query):
                filtered.append({"title": title, "url": link, "domain": domain})

        print(f"Returning {len(filtered)} results")
        return filtered

    except Exception as e:
        print(f"Error: {e}")
        return dummy_results(query)
