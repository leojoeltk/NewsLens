from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from .extractor import source_name_from_url

TRUST_WEIGHTS = {
    "identity_metadata": 20,
    "source_attribution": 20,
    "supporting_links": 25,
    "independent_corroboration": 25,
    "publisher_policy": 10,
}

TRUST_DISCLAIMER = (
    "Trust Score (transparency estimate) reflects observable attribution, evidence links, "
    "independent full-text corroboration, and publisher policy signals. It does not prove whether "
    "an article is true or false, and never uses tone, sentiment, political stance, or source popularity."
)

_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>()\"'\]}]+", re.I)
_QUOTE_RE = re.compile(r'["“«]([^"”»]{12,240})["”»]')
_BYLINE_RE = re.compile(
    r"(?:^|\n)\s*(?:By|Author|Written by|Por|Par|Von)\s*[:\-]?\s*([A-ZÀ-ÖØ-Þ][^\n,;|]{2,60})",
    re.I,
)
_SOCIAL_HOSTS = {
    "twitter.com",
    "x.com",
    "facebook.com",
    "linkedin.com",
    "instagram.com",
    "pinterest.com",
    "reddit.com",
    "whatsapp.com",
}
_EVIDENCE_URL_HINT = re.compile(
    r"(report|study|data|survey|document|record|filing|research|evidence|whitepaper|dataset|"
    r"paper|statistics|official|court|bill|act|\.pdf|\.gov|\.edu|doi\.org|arxiv\.org|who\.int|un\.org)",
    re.I,
)


def _source_identity(article: dict[str, Any]) -> tuple[str, bool]:
    """Return (normalized_source_id, is_identifiable_outlet)."""
    url = str(article.get("source_url") or "").strip()
    if url:
        domain = source_name_from_url(url)
        if domain and domain != "Pasted text":
            return domain.lower(), True
    name = str(article.get("source_name") or "").strip()
    if name and name.lower() not in {"pasted text", "unknown", "unknown source"}:
        return name.lower(), True
    return f"pasted-{article.get('id', 'current')}", False


def _is_syndicated_or_duplicate(
    text_a: str,
    text_b: str,
    word_fn: Any,
) -> bool:
    """Detect likely syndicated wire copies or near-duplicate reprints by full-text overlap."""
    tokens_a = set(word_fn(text_a))
    tokens_b = set(word_fn(text_b))
    if not tokens_a or not tokens_b:
        return False
    jaccard = len(tokens_a & tokens_b) / max(1, len(tokens_a | tokens_b))
    if jaccard >= 0.72:
        return True
    lead_ratio = SequenceMatcher(None, text_a[:1200].lower(), text_b[:1200].lower()).ratio()
    return lead_ratio >= 0.78


def assess_trust_score(
    article: dict[str, Any],
    other_articles: list[dict[str, Any]] | None = None,
    evidence_links: list[dict[str, str]] | None = None,
    policy_links: list[dict[str, str]] | None = None,
    html_extracted: bool = False,
    publisher_research: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an explainable 5-signal Trust Score (transparency estimate)."""
    from .nlp import CLAIM_CUES, DATE_PATTERN, split_sentences, words

    text = str(article.get("article_text") or article.get("text") or "")
    source_url = str(article.get("source_url") or "").strip()
    source_name = str(article.get("source_name") or "").strip()
    author = str(article.get("author") or "").strip()
    published_at = str(article.get("published_at") or "").strip()
    current_id = article.get("id")

    # Stored trust inputs inside tone_evidence when re-assessing saved articles
    tone_ev = article.get("tone_evidence") if isinstance(article.get("tone_evidence"), dict) else {}
    trust_inputs = tone_ev.get("trust_inputs") if isinstance(tone_ev.get("trust_inputs"), dict) else {}
    if evidence_links is None and isinstance(trust_inputs.get("evidence_links"), list):
        evidence_links = trust_inputs["evidence_links"]
    if policy_links is None and isinstance(trust_inputs.get("policy_links"), list):
        policy_links = trust_inputs["policy_links"]
    if not html_extracted and bool(trust_inputs.get("html_extracted")):
        html_extracted = True
    if publisher_research is None and isinstance(trust_inputs.get("publisher_research"), dict):
        publisher_research = trust_inputs["publisher_research"]

    evidence_links = list(evidence_links or [])
    policy_links = list(policy_links or [])

    # ------------------------------------------------------------------
    # Signal 1: Author, publisher, and publication date are identified (20 pts)
    # ------------------------------------------------------------------
    if not author:
        byline_match = _BYLINE_RE.search(text[:600])
        if byline_match:
            author = byline_match.group(1).strip()

    publisher_label = ""
    if source_url:
        publisher_label = source_name_from_url(source_url)
    elif source_name and source_name.lower() != "pasted text":
        publisher_label = source_name

    date_label = published_at
    if not date_label:
        date_match = DATE_PATTERN.search(text)
        if date_match:
            date_label = date_match.group(0)

    s1_evidence: list[dict[str, str]] = []
    if author:
        s1_evidence.append({"label": f"Author: {author}", "url": ""})
    if publisher_label:
        s1_evidence.append({"label": f"Publisher: {publisher_label}", "url": source_url})
    if date_label:
        s1_evidence.append({"label": f"Publication date: {date_label}", "url": ""})

    present_s1 = sum(1 for val in (author, publisher_label, date_label) if val)
    if present_s1 == 3:
        s1_status, s1_points = "Found", 20
        s1_summary = "Author, publisher, and publication date were all identified."
    elif present_s1 > 0:
        s1_status = "Found"
        s1_points = 7 * present_s1
        missing = [
            name
            for name, val in (("author", author), ("publisher", publisher_label), ("publication date", date_label))
            if not val
        ]
        s1_summary = f"Found {present_s1} of 3 identity fields; missing {', '.join(missing)}."
    else:
        s1_status, s1_points = "Not found", 0
        s1_summary = "No author, publisher, or publication date metadata was found in the submitted text."

    # ------------------------------------------------------------------
    # Signal 2: Sources and quotations are clearly attributed (20 pts)
    # ------------------------------------------------------------------
    sentences = split_sentences(text)
    quotes = _QUOTE_RE.findall(text)
    attributed_sentences = [
        s
        for s in sentences
        if CLAIM_CUES.search(s)
        or re.search(r"\b(according to|said|told|spokesperson|officials|researchers)\b", s, re.I)
    ]
    s2_evidence: list[dict[str, str]] = []
    for q in quotes[:2]:
        s2_evidence.append({"label": f'Quoted passage: "{q.strip()}"', "url": ""})
    for sent in attributed_sentences[:3]:
        if len(s2_evidence) >= 4:
            break
        s2_evidence.append({"label": f"Attributed statement: {sent[:180]}", "url": ""})

    if len(attributed_sentences) >= 2 or (quotes and attributed_sentences):
        s2_status, s2_points = "Found", 20
        s2_summary = (
            f"Found {len(attributed_sentences)} attributed statement(s) and {len(quotes)} direct quotation(s)."
        )
    elif attributed_sentences or quotes:
        s2_status, s2_points = "Found", 12
        s2_summary = "Found partial source attribution (one attributed statement or quotation)."
    else:
        s2_status, s2_points = "Not found", 0
        s2_summary = "No clear source attributions or direct quotations were detected."

    # ------------------------------------------------------------------
    # Signal 3: Links to supporting evidence (25 pts)
    # ------------------------------------------------------------------
    combined_links: list[dict[str, str]] = []
    seen_link_urls: set[str] = set()
    for item in evidence_links:
        u = str(item.get("url") or "").strip()
        if u and u not in seen_link_urls:
            seen_link_urls.add(u)
            combined_links.append({"label": str(item.get("label") or u)[:120], "url": u})

    for raw_url in _URL_IN_TEXT_RE.findall(text):
        cleaned_url = raw_url.rstrip(".,;:)")
        if cleaned_url == source_url or cleaned_url in seen_link_urls:
            continue
        host = source_name_from_url(cleaned_url)
        if host in _SOCIAL_HOSTS:
            continue
        seen_link_urls.add(cleaned_url)
        combined_links.append({"label": f"Inline link ({host})", "url": cleaned_url})

    if combined_links:
        primary_links = [
            item
            for item in combined_links
            if _EVIDENCE_URL_HINT.search(f"{item['label']} {item['url']}")
        ]
        s3_status = "Found"
        s3_points = 25 if (primary_links or len(combined_links) >= 2) else 15
        s3_summary = f"Found {len(combined_links)} supporting external/document link(s)."
        s3_evidence = combined_links[:6]
    elif html_extracted or source_url:
        if html_extracted:
            s3_status, s3_points = "Not found", 0
            s3_summary = "No outbound links to supporting reports, data, or primary documents were found in the extracted article body."
            s3_evidence = []
        else:
            s3_status, s3_points = "Unable to assess", None
            s3_summary = "HTML links were not extracted for this entry; cannot inspect outbound evidence links."
            s3_evidence = []
    else:
        s3_status, s3_points = "Unable to assess", None
        s3_summary = "Plain-text paste strips HTML hyperlinks; submit a public article URL to assess supporting evidence links."
        s3_evidence = []

    # ------------------------------------------------------------------
    # Signal 4: Key claims corroborated by independent analyzed articles (25 pts)
    # ------------------------------------------------------------------
    current_src_id, current_has_outlet = _source_identity(article)
    current_kw_set = {
        str(k.get("word") or "").lower()
        for k in (article.get("keywords") or [])
        if isinstance(k, dict) and k.get("word")
    } or set(words(text)[:12])
    key_claims = list(article.get("claims") or []) or [s for s in sentences if CLAIM_CUES.search(s)][:6] or sentences[:4]

    checked_independent: list[dict[str, Any]] = []
    skipped_syndicated: list[dict[str, Any]] = []
    corroborating_matches: list[dict[str, Any]] = []
    corroborating_sources: set[str] = set()
    corroborated_claim_indices: set[int] = set()

    for other in other_articles or []:
        other_id = other.get("id")
        if current_id is not None and other_id == current_id:
            continue
        other_text = str(other.get("article_text") or "")
        if len(other_text) < 60:
            continue
        other_src_id, other_has_outlet = _source_identity(other)
        # Do not count same-domain/same-outlet articles or unidentified pasted texts as independent
        if other_src_id == current_src_id:
            continue
        if not (current_has_outlet and other_has_outlet):
            continue

        if _is_syndicated_or_duplicate(text, other_text, words):
            skipped_syndicated.append(other)
            continue

        other_kw_set = {
            str(k.get("word") or "").lower()
            for k in (other.get("keywords") or [])
            if isinstance(k, dict) and k.get("word")
        } or set(words(other_text)[:12])

        if len(current_kw_set & other_kw_set) < 2:
            continue

        checked_independent.append(other)
        other_sentences = split_sentences(other_text)

        for c_idx, claim in enumerate(key_claims[:8]):
            c_terms = set(words(claim))
            if len(c_terms) < 3:
                continue
            c_nums = set(re.findall(r"\b\d[\d,.]*\b", claim))
            for other_sent in other_sentences:
                o_terms = set(words(other_sent))
                shared = c_terms & o_terms
                if len(shared) < 3:
                    continue
                overlap_ratio = len(shared) / max(1, min(len(c_terms), len(o_terms)))
                if overlap_ratio < 0.32:
                    continue
                o_nums = set(re.findall(r"\b\d[\d,.]*\b", other_sent))
                # If both sentences state numbers and share no exact number, treat as potential discrepancy, not corroboration
                if c_nums and o_nums and not (c_nums & o_nums):
                    continue
                corroborated_claim_indices.add(c_idx)
                corroborating_sources.add(other_src_id)
                corroborating_matches.append(
                    {
                        "other_id": other_id,
                        "other_title": str(other.get("title") or f"Article #{other_id}"),
                        "other_source": other.get("source_name") or other_src_id,
                        "claim": claim[:150],
                        "passage": other_sent[:180],
                    }
                )
                break

    s4_evidence: list[dict[str, str]] = []
    if corroborating_matches:
        s4_status = "Found"
        s4_points = 25 if (len(corroborating_sources) >= 2 or len(corroborated_claim_indices) >= 2) else 15
        s4_summary = (
            f"Corroborated {len(corroborated_claim_indices)} key claim(s) across "
            f"{len(corroborating_sources)} independent analyzed article(s) (full-text comparison)."
        )
        for match in corroborating_matches[:4]:
            s4_evidence.append(
                {
                    "label": f"{match['other_source']} ({match['other_title'][:55]}): \"{match['passage']}\"",
                    "url": f"/article/{match['other_id']}" if match["other_id"] is not None else "",
                }
            )
    elif checked_independent:
        s4_status, s4_points = "Not found", 0
        s4_summary = (
            f"Checked {len(checked_independent)} independent analyzed article(s) on this topic, "
            "but key claims were not corroborated without numeric discrepancies."
        )
        for other in checked_independent[:3]:
            s4_evidence.append(
                {
                    "label": f"Checked independent article: {other.get('title', 'Article')} ({other.get('source_name', '')})",
                    "url": f"/article/{other['id']}" if other.get("id") is not None else "",
                }
            )
    else:
        s4_status, s4_points = "Unable to assess", None
        if skipped_syndicated:
            s4_summary = (
                f"Skipped {len(skipped_syndicated)} near-duplicate/syndicated article(s); no independent "
                "analyzed articles on this topic are available yet."
            )
        else:
            s4_summary = (
                "No other independent analyzed articles on this topic are saved yet. "
                "Analyze or compare another independent outlet's full article to assess corroboration."
            )
        for dup in skipped_syndicated[:2]:
            s4_evidence.append(
                {
                    "label": f"Excluded as likely syndicated/duplicate copy: {dup.get('title', 'Article')}",
                    "url": f"/article/{dup['id']}" if dup.get("id") is not None else "",
                }
            )

    # ------------------------------------------------------------------
    # Signal 5: Publisher's correction or editorial policy is available (10 pts)
    # ------------------------------------------------------------------
    research_policy_refs: list[dict[str, str]] = []
    if isinstance(publisher_research, dict):
        for ref in publisher_research.get("evidence") or []:
            if ref.get("category") in {"Corrections policy", "Editorial standards"} and ref.get("url"):
                research_policy_refs.append(
                    {"label": f"{ref['category']}: {ref.get('title') or ref['url']}", "url": str(ref["url"])}
                )

    all_policy_links = []
    seen_pol: set[str] = set()
    for p in [*policy_links, *research_policy_refs]:
        u = str(p.get("url") or "").strip()
        if u and u not in seen_pol:
            seen_pol.add(u)
            all_policy_links.append({"label": str(p.get("label") or "Editorial / corrections policy")[:120], "url": u})

    if all_policy_links:
        s5_status, s5_points = "Found", 10
        s5_summary = f"Found {len(all_policy_links)} publisher editorial or corrections policy link(s)."
        s5_evidence = all_policy_links[:4]
    elif isinstance(publisher_research, dict) and publisher_research.get("status") in {"references_found", "no_results"}:
        s5_status, s5_points = "Not found", 0
        s5_summary = "No corrections or editorial policy page was found in the article HTML or publisher web search."
        s5_evidence = []
    elif not source_url:
        s5_status, s5_points = "Unable to assess", None
        s5_summary = "No publisher URL was provided; cannot check the publisher's corrections or editorial policy."
        s5_evidence = []
    else:
        s5_status, s5_points = "Unable to assess", None
        s5_summary = (
            "No policy link was exposed in the article page itself. Run Publisher Web Research (with BRAVE_SEARCH_API_KEY) "
            "or inspect the publisher's site footer directly."
        )
        s5_evidence = []

    signals = [
        {
            "id": "identity_metadata",
            "title": "Author, publisher, and publication date are identified",
            "weight": 20,
            "points": s1_points,
            "status": s1_status,
            "summary": s1_summary,
            "evidence": s1_evidence,
        },
        {
            "id": "source_attribution",
            "title": "Sources and quotations are clearly attributed",
            "weight": 20,
            "points": s2_points,
            "status": s2_status,
            "summary": s2_summary,
            "evidence": s2_evidence,
        },
        {
            "id": "supporting_links",
            "title": "Links to supporting evidence, such as reports, data, or primary documents",
            "weight": 25,
            "points": s3_points,
            "status": s3_status,
            "summary": s3_summary,
            "evidence": s3_evidence,
        },
        {
            "id": "independent_corroboration",
            "title": "Key claims are corroborated by independent articles that have been analyzed",
            "weight": 25,
            "points": s4_points,
            "status": s4_status,
            "summary": s4_summary,
            "evidence": s4_evidence,
        },
        {
            "id": "publisher_policy",
            "title": "The publisher's correction or editorial policy is available",
            "weight": 10,
            "points": s5_points,
            "status": s5_status,
            "summary": s5_summary,
            "evidence": s5_evidence,
        },
    ]

    assessed_count = sum(1 for sig in signals if sig["status"] != "Unable to assess")
    raw_score = max(0, min(100, sum(int(sig["points"] or 0) for sig in signals)))
    sufficient = assessed_count >= 3
    display_score = raw_score if sufficient else None
    coverage_label = f"{assessed_count} of 5 signals assessed"
    status_label = f"{raw_score} / 100" if sufficient else "Insufficient information"

    trust_details = [
        (
            f"[{sig['status']}] {sig['title']} (+{sig['points']}/{sig['weight']} pts) — {sig['summary']}"
            if sig["status"] != "Unable to assess"
            else f"[Unable to assess] {sig['title']} (0/{sig['weight']} — not counted): {sig['summary']}"
        )
        for sig in signals
    ]

    return {
        "sufficient": sufficient,
        "score": raw_score,
        "display_score": display_score,
        "status_label": status_label,
        "assessed_count": assessed_count,
        "total_signals": 5,
        "coverage_label": coverage_label,
        "signals": signals,
        "trust_details": trust_details,
        "disclaimer": TRUST_DISCLAIMER,
    }
