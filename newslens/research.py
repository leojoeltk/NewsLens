from __future__ import annotations

import ipaddress
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

BRAVE_ENDPOINT = "https://api.search.brave.com/res/v1/web/search"

RESEARCH_METHOD = (
    "Publisher reliability uses separate evidence about editorial standards, corrections, "
    "ownership and independent assessments. Search results are candidate references only; "
    "snippets are not verified evidence, so they do not produce a reliability score."
)


def extract_public_domain(url_value: str) -> str:
    """Validate a public HTTP(S) URL and return its normalized host domain."""
    if not isinstance(url_value, str) or not url_value.strip():
        raise ValueError("An article URL is required to identify its publisher host.")
    parsed = urllib.parse.urlparse(url_value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Only public HTTP or HTTPS article links are supported.")
    hostname = parsed.hostname.lower().removeprefix("www.")
    if hostname in {"localhost", "localhost.localdomain"} or "." not in hostname:
        raise ValueError("Publisher research needs a public website domain.")
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        return hostname
    raise ValueError("Publisher research needs a public website domain.")


def _safe_result(result: dict[str, Any], category: str, checked_at: str) -> dict[str, Any] | None:
    raw_url = str(result.get("url") or "").strip()
    if not raw_url:
        return None
    parsed = urllib.parse.urlparse(raw_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    publisher = parsed.hostname.lower().removeprefix("www.")
    page_age = result.get("page_age")
    return {
        "category": category,
        "title": str(result.get("title") or publisher)[:240],
        "url": raw_url,
        "publisher": publisher,
        "description": str(result.get("description") or "")[:500],
        "publishedAt": page_age if isinstance(page_age, str) else None,
        "retrievedAt": checked_at,
    }


def _brave_search(query: str, api_key: str, timeout: int = 12) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode({"q": query, "count": "5", "country": "ALL"})
    req = urllib.request.Request(
        f"{BRAVE_ENDPOINT}?{params}",
        headers={
            "Accept": "application/json",
            "X-Subscription-Token": api_key,
            "User-Agent": "NewsLens/1.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status < 200 or resp.status >= 300:
            raise RuntimeError("The configured search provider did not return results.")
        payload = json.loads(resp.read(1_000_000).decode("utf-8"))
    results = (payload.get("web") or {}).get("results")
    return results if isinstance(results, list) else []


def research_publisher(url_or_domain: str, api_key: str = "") -> dict[str, Any]:
    """Query Brave Search API for candidate publisher accountability & ownership references."""
    if re.match(r"^https?://", str(url_or_domain).strip(), re.I):
        domain = extract_public_domain(url_or_domain)
    else:
        cleaned = str(url_or_domain or "").strip().lower().removeprefix("www.")
        if not cleaned or "." not in cleaned or cleaned in {"localhost", "localhost.localdomain"}:
            raise ValueError("Publisher research needs a public website domain.")
        try:
            ipaddress.ip_address(cleaned)
            raise ValueError("Publisher research needs a public website domain.")
        except ValueError as err:
            if "public website domain" in str(err):
                raise
        domain = cleaned

    checked_at = datetime.now(timezone.utc).isoformat()
    provider_name = "Brave Search API"

    if not api_key:
        return {
            "status": "not_configured",
            "provider": provider_name,
            "domain": domain,
            "checkedAt": checked_at,
            "score": None,
            "rating": "Insufficient evidence",
            "confidence": "Unavailable",
            "coverage": "No web research provider is configured.",
            "method": RESEARCH_METHOD,
            "evidence": [],
            "setupMessage": (
                "Add BRAVE_SEARCH_API_KEY to .env or the server environment to search for current publisher "
                "references. No sources or score are shown until a provider returns results."
            ),
        }

    queries = [
        ("Ownership and funding", f"site:{domain} (ownership OR owner OR funding OR financial disclosures)"),
        ("Editorial standards", f"site:{domain} (editorial standards OR ethics policy OR editorial guidelines)"),
        ("Corrections policy", f"site:{domain} (corrections policy OR corrections OR corrections and updates)"),
        ("Independent assessment", f'"{domain}" (NewsGuard OR Ad Fontes OR media reliability rating)'),
    ]

    try:
        evidence: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for category, query in queries:
            rows = _brave_search(query, api_key)
            for row in rows:
                if not isinstance(row, dict):
                    continue
                item = _safe_result(row, category, checked_at)
                if item and item["url"] not in seen_urls:
                    seen_urls.add(item["url"])
                    evidence.append(item)

        count = len(evidence)
        return {
            "status": "references_found" if count else "no_results",
            "provider": provider_name,
            "domain": domain,
            "checkedAt": checked_at,
            "score": None,
            "rating": "Insufficient evidence",
            "confidence": "Low" if count else "Unavailable",
            "coverage": (
                f"{count} search reference{'s' if count != 1 else ''} retrieved across "
                f"{len(queries)} requested evidence areas. References are unverified search candidates."
            ),
            "method": RESEARCH_METHOD,
            "evidence": evidence,
            "setupMessage": "" if count else "The search provider returned no references for this publisher.",
        }
    except Exception:
        return {
            "status": "provider_error",
            "provider": provider_name,
            "domain": domain,
            "checkedAt": checked_at,
            "score": None,
            "rating": "Insufficient evidence",
            "confidence": "Unavailable",
            "coverage": "The provider request did not complete.",
            "method": RESEARCH_METHOD,
            "evidence": [],
            "setupMessage": (
                "Publisher research is temporarily unavailable. Check the provider key and server logs, then try again."
            ),
        }
