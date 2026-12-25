from __future__ import annotations

import gzip
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any

from bs4 import BeautifulSoup

try:
    import defusedxml.ElementTree as ET
except ImportError:  # pragma: no cover
    import xml.etree.ElementTree as ET

from .config import MAX_ARTICLE_CHARS

SENSITIVE_TERMS = {
    "graphic violence",
    "sexual assault",
    "suicide",
    "self-harm",
    "mass shooting",
    "child abuse",
    "sexual violence",
    "torture",
    "murder",
    "beheaded",
    "rape",
}


def clean_text(text: str) -> str:
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()


def is_sensitive(text: str) -> list[str]:
    lowered = text.lower()
    return [term for term in sorted(SENSITIVE_TERMS) if term in lowered]


def source_name_from_url(source_url: str | None) -> str:
    if not source_url:
        return "Pasted text"
    host = urllib.parse.urlparse(source_url).hostname or ""
    return host.lower().removeprefix("www.") or "Pasted text"


def host_label(url: str) -> str:
    """Return normalized hostname without leading www. for display."""
    parsed = urllib.parse.urlparse(url.strip())
    return (parsed.hostname or "").lower().removeprefix("www.")


def validate_public_url(candidate: str) -> None:
    parts = urllib.parse.urlparse(candidate.strip())
    host = (parts.hostname or "").lower()
    if (
        parts.scheme not in {"http", "https"}
        or not host
        or parts.username
        or parts.password
        or parts.port not in {None, 80, 443}
    ):
        raise ValueError("Only public HTTP/HTTPS article links on standard ports are supported.")
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal")):
        raise ValueError("Local network links are not supported.")
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
            raw_addrs = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            addresses = [ipaddress.ip_address(item[4][0].split("%", 1)[0]) for item in raw_addrs]
        except (OSError, ValueError) as error:
            raise ValueError(
                "That article host could not be resolved as a public address. Paste the article text instead."
            ) from error
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("Local or private network links are not supported.")


def _first_meta(soup: BeautifulSoup, *selectors: tuple[str, str]) -> str:
    for attr, value in selectors:
        tag = soup.find("meta", attrs={attr: value})
        if tag and tag.get("content"):
            return str(tag["content"]).strip()
    return ""


def _robots_allows(robots_text: str, target_url: str, user_agent: str = "NewsLens/1.0") -> bool:
    """Evaluate basic robots.txt Allow/Disallow rules (longest-match wins)."""
    groups: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw_line in robots_text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        key_lower = key.lower()
        if key_lower == "user-agent":
            if current is None or current["has_rules"]:
                current = {"agents": [], "rules": [], "has_rules": False}
                groups.append(current)
            current["agents"].append(value.lower())
        elif key_lower in {"allow", "disallow"} and current is not None:
            current["has_rules"] = True
            if value:
                current["rules"].append((key_lower == "allow", value))

    ua_lower = user_agent.lower()
    named = [g for g in groups if any(agent != "*" and ua_lower.startswith(agent) for agent in g["agents"])]
    selected = named or [g for g in groups if "*" in g["agents"]]

    parsed = urllib.parse.urlparse(target_url)
    path = f"{parsed.path or '/'}{('?' + parsed.query) if parsed.query else ''}"

    matches: list[tuple[int, bool]] = []
    for grp in selected:
        for allow, rule_val in grp["rules"]:
            escaped = re.escape(rule_val).replace(r"\*", ".*").replace(r"\$", "$")
            if re.match(rf"^{escaped}", path):
                matches.append((len(rule_val), allow))

    if not matches:
        return True
    matches.sort(key=lambda item: item[0], reverse=True)
    return matches[0][1]


def _check_robots_txt(url: str, opener: urllib.request.OpenerDirector, user_agent: str = "NewsLens/1.0") -> None:
    parsed = urllib.parse.urlparse(url.strip())
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    validate_public_url(robots_url)
    req = urllib.request.Request(robots_url, headers={"User-Agent": user_agent})
    try:
        with opener.open(req, timeout=5) as resp:
            status = getattr(resp, "status", 200)
            if status in {401, 403}:
                raise ValueError(
                    "The publisher access policy does not permit automated extraction. Paste the article text instead."
                )
            if 200 <= status < 300:
                body = resp.read(100_000).decode("utf-8", errors="replace")
                if not _robots_allows(body, url, user_agent=user_agent):
                    raise ValueError(
                        "The publisher robots.txt policy disallows automated reading of this path. Paste the article text instead."
                    )
    except ValueError:
        raise
    except urllib.error.HTTPError as err:
        if err.code in {401, 403}:
            raise ValueError(
                "The publisher access policy does not permit automated extraction. Paste the article text instead."
            ) from err
        if err.code in {404, 410}:
            return
        raise ValueError(
            "The publisher access policy could not be confirmed. Paste the article text instead."
        ) from err
    except Exception as err:
        raise ValueError(
            "The publisher access policy could not be checked, so this page was not fetched. Paste the article text instead."
        ) from err


def extract_article(url: str) -> dict[str, str]:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Enter a public article link beginning with http:// or https://.")

    validate_public_url(url)

    class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            absolute_url = urllib.parse.urljoin(req.full_url, newurl)
            validate_public_url(absolute_url)
            return super().redirect_request(req, fp, code, msg, headers, absolute_url)

    user_agent = "NewsLens/1.0 (public article reader)"
    req = urllib.request.Request(
        url.strip(),
        headers={
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    try:
        opener = urllib.request.build_opener(SafeRedirectHandler)
        _check_robots_txt(url.strip(), opener, user_agent=user_agent)
        with opener.open(req, timeout=10) as response:
            if response.status != 200:
                raise ValueError(f"The article page returned status {response.status} and could not be opened.")
            ctype = response.headers.get("Content-Type", "text/html").lower()
            if "text/html" not in ctype and "application/xhtml+xml" not in ctype:
                raise ValueError("That link does not appear to be an HTML article. Paste its text instead.")
            raw = response.read(2_000_000)
            encoding = (response.headers.get("Content-Encoding") or "").lower()
            if "gzip" in encoding:
                raw = gzip.decompress(raw)
            elif "deflate" in encoding:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
            final_url = getattr(response, "url", url.strip()) or url.strip()
    except ValueError:
        raise
    except urllib.error.HTTPError as error:
        if error.code in {401, 403}:
            raise ValueError(
                f"This publisher blocked automated reading (HTTP {error.code}). "
                "NewsLens does not bypass site restrictions — paste the article text instead."
            ) from error
        if error.code == 429:
            raise ValueError(
                "This site rate-limited automated requests (HTTP 429). Paste the article text instead."
            ) from error
        if error.code in {404, 410}:
            raise ValueError(f"That article link was not found (HTTP {error.code}).") from error
        raise ValueError(f"Could not retrieve that page (HTTP {error.code}). Paste the article text instead.") from error
    except Exception as error:
        raise ValueError(
            "Could not retrieve that page (network timeout or blocked connection). Paste the article text instead."
        ) from error

    soup = BeautifulSoup(raw, "html.parser")
    og_title = _first_meta(soup, ("property", "og:title"), ("name", "twitter:title"))
    h1 = soup.find("h1").get_text(" ", strip=True) if soup.find("h1") else ""
    doc_title = soup.title.get_text(" ", strip=True) if soup.title else ""
    title = (og_title or h1 or doc_title or "Article from link")[:300]

    author = _first_meta(soup, ("name", "author"), ("property", "article:author"), ("name", "byl"))[:160]
    if not author:
        author_tag = soup.find(attrs={"rel": "author"}) or soup.find(attrs={"itemprop": "author"})
        if author_tag:
            author = author_tag.get_text(" ", strip=True)[:160]
    published_at = _first_meta(
        soup,
        ("property", "article:published_time"),
        ("name", "publishdate"),
        ("name", "pubdate"),
        ("name", "date"),
    )[:80]
    if not published_at:
        time_tag = soup.find("time")
        if time_tag:
            published_at = str(time_tag.get("datetime") or time_tag.get_text(" ", strip=True))[:80]
    site_name = _first_meta(soup, ("property", "og:site_name")) or source_name_from_url(final_url)

    base_host = source_name_from_url(final_url)
    policy_links: list[dict[str, str]] = []
    seen_policy: set[str] = set()
    policy_pattern = re.compile(
        r"(correction|editorial[-_ ]?(policy|standards|guidelines|ethics)|ethics[-_ ]?policy|"
        r"standards[-_ ]?(and|&)[-_ ]?practices|newsroom[-_ ]?standards)",
        re.I,
    )
    for anchor in soup.find_all("a", href=True):
        href = urllib.parse.urljoin(final_url, str(anchor["href"]).strip())
        parsed_href = urllib.parse.urlparse(href)
        if parsed_href.scheme not in {"http", "https"}:
            continue
        link_text = anchor.get_text(" ", strip=True)[:120]
        if policy_pattern.search(f"{parsed_href.path} {link_text}"):
            link_host = (parsed_href.hostname or "").lower().removeprefix("www.")
            if link_host == base_host or link_host.endswith("." + base_host) or not link_host:
                if href not in seen_policy:
                    seen_policy.add(href)
                    policy_links.append({"label": link_text or "Editorial / corrections policy", "url": href})
                    if len(policy_links) >= 5:
                        break

    for node in soup(["script", "style", "nav", "footer", "header", "aside", "noscript", "form", "svg"]):
        node.decompose()

    candidates = [
        *soup.find_all("article"),
        *soup.find_all(attrs={"itemprop": "articleBody"}),
        *( [soup.find("main")] if soup.find("main") else [] ),
        *( [soup.body] if soup.body else [] ),
        soup,
    ]
    content = ""
    chosen_container = soup
    for container in candidates:
        paragraphs = [p.get_text(" ", strip=True) for p in container.find_all(["p", "h1", "h2", "h3"])]
        candidate_text = clean_text("\n".join(part for part in paragraphs if part))
        if len(candidate_text) >= 120:
            content = candidate_text
            chosen_container = container
            break
        if len(candidate_text) > len(content):
            content = candidate_text
            chosen_container = container

    if len(content) < 120:
        raise ValueError(
            "Readable article text was not found on that page (it may require JavaScript or a subscription). "
            "Paste the article text instead."
        )

    evidence_links: list[dict[str, str]] = []
    seen_evidence: set[str] = set()
    social_hosts = {"twitter.com", "x.com", "facebook.com", "linkedin.com", "instagram.com", "pinterest.com", "reddit.com", "whatsapp.com"}
    evidence_hint = re.compile(
        r"(report|study|data|survey|document|record|filing|research|evidence|whitepaper|dataset|"
        r"paper|statistics|official|court|bill|act|pdf|\.gov|\.edu|doi\.org|arxiv\.org|who\.int|un\.org)",
        re.I,
    )
    for p_node in chosen_container.find_all(["p", "li", "blockquote"]):
        p_text = p_node.get_text(" ", strip=True)
        for anchor in p_node.find_all("a", href=True):
            href = urllib.parse.urljoin(final_url, str(anchor["href"]).strip())
            parsed_href = urllib.parse.urlparse(href)
            if parsed_href.scheme not in {"http", "https"}:
                continue
            link_host = (parsed_href.hostname or "").lower().removeprefix("www.")
            if not link_host or link_host in social_hosts or href == final_url:
                continue
            if link_host == base_host and not evidence_hint.search(f"{parsed_href.path} {anchor.get_text(' ', strip=True)}"):
                continue
            anchor_label = anchor.get_text(" ", strip=True)[:120] or link_host
            is_primary = (
                link_host.endswith((".gov", ".edu"))
                or any(d in link_host for d in ("doi.org", "arxiv.org", "who.int", "un.org", "europa.eu", "oecd.org"))
                or parsed_href.path.lower().endswith(".pdf")
                or bool(evidence_hint.search(f"{anchor_label} {p_text[:200]}"))
                or link_host != base_host
            )
            if is_primary and href not in seen_evidence:
                seen_evidence.add(href)
                evidence_links.append({"label": anchor_label, "url": href})
                if len(evidence_links) >= 8:
                    break
        if len(evidence_links) >= 8:
            break

    return {
        "title": title,
        "text": content[:MAX_ARTICLE_CHARS],
        "author": author,
        "published_at": published_at,
        "source_name": site_name[:120],
        "evidence_links": evidence_links,
        "policy_links": policy_links,
        "html_extracted": True,
    }


NEWS_EDITIONS: dict[str, tuple[str, str]] = {
    "en": ("en", "US"),
    "es": ("es", "ES"),
    "fr": ("fr", "FR"),
    "de": ("de", "DE"),
    "pt": ("pt-PT", "PT"),
    "it": ("it", "IT"),
    "hi": ("hi", "IN"),
    "ta": ("ta", "IN"),
    "te": ("te", "IN"),
    "bn": ("bn", "IN"),
    "mr": ("mr", "IN"),
    "ml": ("ml", "IN"),
    "ar": ("ar", "EG"),
    "ru": ("ru", "RU"),
    "uk": ("uk", "UA"),
    "zh-cn": ("zh-CN", "CN"),
    "zh-tw": ("zh-TW", "TW"),
    "ja": ("ja", "JP"),
    "ko": ("ko", "KR"),
    "tr": ("tr", "TR"),
    "id": ("id", "ID"),
    "nl": ("nl", "NL"),
    "pl": ("pl", "PL"),
    "vi": ("vi", "VN"),
    "th": ("th", "TH"),
    "he": ("he", "IL"),
    "el": ("el", "GR"),
}


def build_google_news_rss_url(query: str, lang: str = "auto") -> str:
    """Build a Google News RSS search URL, optionally localized to a target language edition."""
    params: dict[str, str] = {"q": query}
    code = (lang or "").strip().lower()
    if code in NEWS_EDITIONS:
        hl, gl = NEWS_EDITIONS[code]
        params["hl"] = hl
        params["gl"] = gl
        params["ceid"] = f"{gl}:{hl}"
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode(params)


def news_search(query: str, limit: int = 6, adult: bool = False, lang: str = "auto") -> list[dict[str, Any]]:
    query = " ".join(query.split())[:120]
    if not query:
        return []
    feed_url = build_google_news_rss_url(query, lang=lang)
    req = urllib.request.Request(feed_url, headers={"User-Agent": "NewsLens/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            root = ET.fromstring(response.read(1_000_000))
    except Exception:
        return []

    results: list[dict[str, Any]] = []
    for item in root.findall("./channel/item"):
        title = item.findtext("title", "News article")
        link = (item.findtext("link", "") or "").strip()
        if not link.startswith(("http://", "https://")):
            continue
        description = BeautifulSoup(item.findtext("description", ""), "html.parser").get_text(" ", strip=True)
        source = item.findtext("source", "News source")
        pubdate = item.findtext("pubDate", "")
        sensitive = is_sensitive(f"{title} {description}")
        if not adult and sensitive:
            continue
        image_url = ""
        for element in item.iter():
            if element.tag.rsplit("}", 1)[-1].lower() in {"thumbnail", "content"}:
                candidate = element.attrib.get("url", "")
                image_path = urllib.parse.urlparse(candidate).path.lower()
                image_type = element.attrib.get("type", "").lower()
                if candidate.startswith("https://") and (
                    image_type.startswith("image/")
                    or image_path.endswith((".jpg", ".jpeg", ".png", ".webp"))
                ):
                    image_url = candidate
                    break
        results.append(
            {
                "title": title,
                "url": link,
                "description": description[:220],
                "source": source,
                "date": pubdate,
                "image_url": image_url if adult else "",
                "sensitive": bool(sensitive),
            }
        )
        if len(results) >= limit:
            break
    return results
