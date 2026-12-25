from __future__ import annotations

import json
import math
import re
from collections import Counter
from typing import Any

from .ai_provider import AIProviderAdapter
from .extractor import source_name_from_url
from .nlp import CLAIM_CUES, split_sentences, words
from .trust import assess_trust_score


def _tfidf_cosine_matrix(texts: list[str]) -> list[list[int]]:
    n = len(texts)
    if n == 0:
        return []
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        matrix = TfidfVectorizer(tokenizer=words, token_pattern=None, lowercase=False, max_features=1500).fit_transform(texts)
        sim = cosine_similarity(matrix)
        return [[round(float(sim[i][j]) * 100) for j in range(n)] for i in range(n)]
    except Exception:
        doc_tokens = [Counter(words(t)) for t in texts]
        df: Counter[str] = Counter()
        for counts in doc_tokens:
            df.update(counts.keys())
        vectors: list[dict[str, float]] = []
        for counts in doc_tokens:
            total = sum(counts.values()) or 1
            vec = {
                term: (cnt / total) * (math.log((n + 1) / (df[term] + 1)) + 1.0)
                for term, cnt in counts.items()
            }
            vectors.append(vec)
        out: list[list[int]] = []
        for i in range(n):
            row: list[int] = []
            norm_i = math.sqrt(sum(v * v for v in vectors[i].values())) or 1.0
            for j in range(n):
                if i == j:
                    row.append(100)
                else:
                    norm_j = math.sqrt(sum(v * v for v in vectors[j].values())) or 1.0
                    dot = sum(val * vectors[j].get(term, 0.0) for term, val in vectors[i].items())
                    row.append(round((dot / (norm_i * norm_j)) * 100))
            out.append(row)
        return out


def compare_articles(
    articles: list[dict[str, Any]], ai_adapter: AIProviderAdapter | None = None
) -> dict[str, Any]:
    tokens = [set(words(article["article_text"])) for article in articles]
    tfidf_sim = _tfidf_cosine_matrix([article["article_text"] for article in articles])

    numeric_sentences: list[list[tuple[str, list[str], set[str]]]] = []
    for article in articles:
        candidates = []
        for sentence in split_sentences(article.get("article_text", "")):
            numbers = re.findall(r"\b\d[\d,.%]*\b", sentence)
            if numbers:
                candidates.append((sentence, numbers, set(words(sentence))))
            if len(candidates) >= 60:
                break
        numeric_sentences.append(candidates)

    common = sorted(set.intersection(*tokens))[:35] if tokens else []
    pairs: list[dict[str, Any]] = []
    review_items: list[dict[str, Any]] = []
    claim_pairs: list[dict[str, Any]] = []

    for left in range(len(articles)):
        for right in range(left + 1, len(articles)):
            a, b = tokens[left], tokens[right]
            overlap = len(a & b) / max(1, len(a | b))
            cosine_pct = tfidf_sim[left][right]
            pairs.append(
                {
                    "left_id": articles[left]["id"],
                    "right_id": articles[right]["id"],
                    "left_title": articles[left]["title"],
                    "right_title": articles[right]["title"],
                    "left_source": source_name_from_url(articles[left].get("source_url")),
                    "right_source": source_name_from_url(articles[right].get("source_url")),
                    "lexical_overlap": round(overlap * 100),
                    "vector_similarity": cosine_pct,
                    "similarity_estimate": cosine_pct,
                    "shared_terms": sorted(a & b)[:18],
                    "left_unique_terms": sorted(a - b)[:12],
                    "right_unique_terms": sorted(b - a)[:12],
                }
            )

            claims_a = articles[left].get("claims") or [
                s for s in split_sentences(articles[left]["article_text"]) if CLAIM_CUES.search(s)
            ][:8]
            claims_b = articles[right].get("claims") or [
                s for s in split_sentences(articles[right]["article_text"]) if CLAIM_CUES.search(s)
            ][:8]
            for claim_a in claims_a:
                if len(claim_pairs) >= 24:
                    break
                for claim_b in claims_b:
                    if len(claim_pairs) >= 24:
                        break
                    shared_claim_terms = set(words(claim_a)) & set(words(claim_b))
                    if len(shared_claim_terms) >= 3:
                        claim_pairs.append(
                            {
                                "left_id": articles[left]["id"],
                                "left_title": articles[left]["title"],
                                "left_source": source_name_from_url(articles[left].get("source_url")),
                                "left_url": articles[left].get("source_url") or "",
                                "left_excerpt": claim_a,
                                "right_id": articles[right]["id"],
                                "right_title": articles[right]["title"],
                                "right_source": source_name_from_url(articles[right].get("source_url")),
                                "right_url": articles[right].get("source_url") or "",
                                "right_excerpt": claim_b,
                                "shared_terms": sorted(shared_claim_terms)[:10],
                            }
                        )

            for sentence_a, numbers_a, terms_a in numeric_sentences[left]:
                if len(review_items) >= 12:
                    break
                for sentence_b, numbers_b, terms_b in numeric_sentences[right]:
                    if len(review_items) >= 12:
                        break
                    if set(numbers_a) == set(numbers_b):
                        continue
                    shared = terms_a & terms_b
                    if len(shared) >= 2:
                        review_items.append(
                            {
                                "left_id": articles[left]["id"],
                                "left_title": articles[left]["title"],
                                "left_source": articles[left].get("source_url") or "Pasted text",
                                "left_excerpt": sentence_a,
                                "right_id": articles[right]["id"],
                                "right_title": articles[right]["title"],
                                "right_source": articles[right].get("source_url") or "Pasted text",
                                "right_excerpt": sentence_b,
                                "shared_terms": sorted(shared)[:8],
                            }
                        )

    ai_comp = ai_adapter.compare_synthesis(articles) if ai_adapter and ai_adapter.enabled else None
    similarity_method = "TF-IDF vector similarity estimate (local lexical model)"
    if ai_comp and isinstance(ai_comp.get("semantic_similarity"), dict):
        sem_map = ai_comp["semantic_similarity"]
        updated_any = False
        for pair in pairs:
            key = f"{min(pair['left_id'], pair['right_id'])}-{max(pair['left_id'], pair['right_id'])}"
            if key in sem_map and isinstance(sem_map[key], (int, float)):
                pair["similarity_estimate"] = max(0, min(100, int(round(sem_map[key]))))
                updated_any = True
        if updated_any:
            similarity_method = f"AI-assisted semantic similarity estimate ({ai_adapter.model})"

    pair_lookup = {
        (min(p["left_id"], p["right_id"]), max(p["left_id"], p["right_id"])): p["similarity_estimate"]
        for p in pairs
    }
    matrix = []
    for left, article in enumerate(articles):
        values = []
        for right, other in enumerate(articles):
            if left == right:
                values.append(100)
            else:
                values.append(pair_lookup[(min(article["id"], other["id"]), max(article["id"], other["id"]))])
        matrix.append({"id": article["id"], "title": article["title"], "values": values})

    source_counts = Counter(source_name_from_url(article.get("source_url")) for article in articles)
    tone_set = Counter(a["tone"] for a in articles)
    avg_sim = round(sum(p["similarity_estimate"] for p in pairs) / max(len(pairs), 1))

    written_explanation = (
        f"Across {len(articles)} articles from {len(source_counts)} source(s), "
        f"estimated pairwise similarity averages {avg_sim}% ({similarity_method}). "
        f"Tones observed: {', '.join(f'{k} ({v})' for k, v in tone_set.items())}. "
        + (
            f"Shared vocabulary includes {', '.join(common[:6])}."
            if common
            else "Very little vocabulary overlaps across all selected articles."
        )
    )
    common_facts: list[str] = []
    perspective_differences: list[str] = []
    article_trust_map: dict[int, dict[str, Any]] = {}
    for a in articles:
        ta = assess_trust_score(a, other_articles=articles)
        article_trust_map[int(a["id"])] = ta
        perspective_differences.append(
            f"{source_name_from_url(a.get('source_url'))}: {a['tone']} tone estimate, "
            f"Trust Score {ta['status_label']} ({ta['coverage_label']}), "
            f"focuses on {', '.join(k['word'] for k in (a.get('keywords') or [])[:4]) or 'general terms'}."
        )
    contradiction_candidates: list[dict[str, Any]] = []

    if ai_comp:
        written_explanation = str(ai_comp.get("written_explanation") or written_explanation)
        if isinstance(ai_comp.get("common_facts"), list):
            common_facts = [str(x) for x in ai_comp["common_facts"][:5] if str(x).strip()]
        if isinstance(ai_comp.get("perspective_differences"), list) and ai_comp["perspective_differences"]:
            perspective_differences = [str(x) for x in ai_comp["perspective_differences"][:5] if str(x).strip()]
        if isinstance(ai_comp.get("contradiction_candidates"), list):
            contradiction_candidates = [c for c in ai_comp["contradiction_candidates"][:6] if isinstance(c, dict)]

    return {
        "articles": [
            {
                "id": a["id"],
                "title": a["title"],
                "source_url": a.get("source_url") or "",
                "source": source_name_from_url(a.get("source_url")),
                "summary": a["summary"],
                "summary_method": a.get("summary_method", "extractive"),
                "tone": a["tone"],
                "tone_strength": a["tone_strength"],
                "trust_score": a["trust_score"],
                "trust_assessment": article_trust_map.get(int(a["id"])),
                "reading_minutes": a.get("reading_minutes", 1),
                "reading_complexity": (a.get("reading_complexity") or {}).get("label", "Unavailable"),
                "keywords": a.get("keywords", []),
                "entities": a.get("entities", {}),
                "claims": a.get("claims")
                or [s for s in split_sentences(a["article_text"]) if CLAIM_CUES.search(s)][:8],
                "timeline": a.get("timeline", []),
            }
            for a in articles
        ],
        "common_terms": common,
        "common_facts": common_facts,
        "unique_terms": {
            str(a["id"]): sorted(tokens[i] - set.intersection(*tokens))[:18] if tokens else []
            for i, a in enumerate(articles)
        },
        "pairs": pairs,
        "matrix": matrix,
        "claim_pairs": claim_pairs,
        "review_items": review_items,
        "contradiction_candidates": contradiction_candidates,
        "perspective_differences": perspective_differences,
        "written_explanation": written_explanation,
        "similarity_method": similarity_method,
        "source_counts": dict(source_counts),
        "method_note": (
            f"Similarity scores use {similarity_method}. They are estimates, not semantic proof of agreement or truth."
        ),
        "discrepancy_note": (
            "Discrepancies and contradiction candidates require human review; wording, dates, or context can change meaning."
        ),
    }


def build_topic_clusters(analyses: list[dict[str, Any]], max_clusters: int = 6) -> list[dict[str, Any]]:
    if not analyses:
        return []
    recent = analyses[:60]
    clusters: dict[str, list[dict[str, Any]]] = {}
    for item in recent:
        kws = item.get("keywords") or []
        top_word = kws[0]["word"] if kws else "general"
        clusters.setdefault(top_word, []).append(item)

    sorted_clusters = sorted(clusters.items(), key=lambda kv: len(kv[1]), reverse=True)[:max_clusters]
    output: list[dict[str, Any]] = []
    for topic, items in sorted_clusters:
        secondary: Counter[str] = Counter()
        for row in items:
            for kw in (row.get("keywords") or [])[:4]:
                if kw["word"] != topic:
                    secondary[kw["word"]] += 1
        output.append(
            {
                "topic": topic,
                "count": len(items),
                "related_terms": [w for w, _ in secondary.most_common(4)],
                "articles": [{"id": r["id"], "title": r["title"]} for r in items[:4]],
                "examples": [r["title"] for r in items[:3]],
            }
        )
    return output


def build_dashboard_data(
    analyses: list[dict[str, Any]],
    comparisons: list[dict[str, Any]],
) -> dict[str, Any]:
    total = len(analyses)
    compared_ids: set[int] = set()
    for comp in comparisons:
        for aid in comp.get("analysis_ids") or []:
            try:
                compared_ids.add(int(aid))
            except (TypeError, ValueError):
                pass
    visible_ids = {int(a["id"]) for a in analyses}
    compared = len(compared_ids & visible_ids)

    tones = Counter(a["tone"] for a in analyses)
    sources = Counter(source_name_from_url(a.get("source_url")) for a in analyses if a.get("source_url"))
    keywords: Counter[str] = Counter()
    entities: Counter[str] = Counter()
    co_mentions: Counter[tuple[str, str]] = Counter()

    for item in analyses:
        for kw in item.get("keywords") or []:
            if isinstance(kw, dict) and "word" in kw and "count" in kw:
                keywords[kw["word"]] += int(kw["count"])
        ent = item.get("entities") or {}
        names = sorted({n for grp in ("people", "organizations", "locations") for n in (ent.get(grp) or [])})
        entities.update(names)
        for i, left in enumerate(names):
            for right in names[i + 1 :]:
                co_mentions[(left, right)] += 1

    clusters = build_topic_clusters(analyses)
    recent_sample = analyses[:5]
    recent_similarity = []
    if len(recent_sample) >= 2:
        sim = _tfidf_cosine_matrix([r["article_text"] for r in recent_sample])
        recent_similarity = [
            {"id": recent_sample[i]["id"], "title": recent_sample[i]["title"][:36], "values": sim[i]}
            for i in range(len(recent_sample))
        ]

    coverage_diversity = {
        "distinct_sources": len(sources),
        "pasted_only": sum(1 for a in analyses if not a.get("source_url")),
        "tone_categories_used": len([k for k, v in tones.items() if v > 0 and k != "Unavailable"]),
        "top_source_share_pct": (
            round((sources.most_common(1)[0][1] / max(sum(sources.values()), 1)) * 100)
            if sources
            else 0
        ),
    }

    sufficient_scores: list[int] = []
    for a in analyses:
        ta = a.get("trust_assessment") or (a.get("tone_evidence") or {}).get("trust_assessment")
        if isinstance(ta, dict):
            if ta.get("sufficient") and ta.get("display_score") is not None:
                sufficient_scores.append(int(ta["display_score"]))
        elif a.get("trust_score") is not None:
            sufficient_scores.append(int(a["trust_score"]))

    avg_trust_score = (
        round(sum(sufficient_scores) / len(sufficient_scores))
        if sufficient_scores
        else None
    )

    return {
        "total": total,
        "compared": compared,
        "saved_comparisons": len(comparisons),
        "avg_trust_score": avg_trust_score,
        "tones": dict(tones),
        "sources": dict(sources.most_common(8)),
        "keywords": dict(keywords.most_common(10)),
        "entities": dict(entities.most_common(10)),
        "entity_mentions": [
            {"pair": f"{left} · {right}", "count": count}
            for (left, right), count in co_mentions.most_common(10)
        ],
        "topics": clusters,
        "coverage_diversity": coverage_diversity,
        "recent_similarity": recent_similarity,
    }


def build_article_comparison_status(
    article_id: int,
    analyses: list[dict[str, Any]],
    comparisons: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute whether an article appears in saved comparisons and with how many other sources."""
    by_id = {int(a["id"]): a for a in analyses if a.get("id") is not None}
    matching: list[dict[str, Any]] = []
    other_ids: set[int] = set()
    for comp in comparisons:
        ids_in_comp: list[int] = []
        for raw_id in comp.get("analysis_ids") or []:
            try:
                ids_in_comp.append(int(raw_id))
            except (TypeError, ValueError):
                continue
        if int(article_id) in ids_in_comp:
            matching.append(comp)
            for aid in ids_in_comp:
                if aid != int(article_id) and aid in by_id:
                    other_ids.add(aid)

    other_articles = [by_id[oid] for oid in sorted(other_ids)]
    distinct_domains = {
        source_name_from_url(a.get("source_url"))
        for a in other_articles
        if a.get("source_url")
    }
    distinct_sources = {
        (
            source_name_from_url(a.get("source_url"))
            if a.get("source_url")
            else (
                a.get("source_name")
                if a.get("source_name") and a.get("source_name") != "Pasted text"
                else f"Pasted article #{a['id']}"
            )
        )
        for a in other_articles
    }
    return {
        "compared": bool(matching),
        "comparison_count": len(matching),
        "other_article_count": len(other_articles),
        "other_source_count": len(distinct_sources),
        "other_domain_count": len(distinct_domains),
        "other_sources": sorted(distinct_sources),
        "comparisons": [
            {
                "id": c["id"],
                "title": c["title"],
                "created_at": str(c.get("created_at") or "")[:10],
            }
            for c in matching
        ],
    }


def answer_question(
    question: str,
    articles: list[dict[str, Any]],
    ai_adapter: AIProviderAdapter | None = None,
) -> dict[str, Any]:
    question = question.strip()[:400]
    if not question:
        raise ValueError("Enter a question about the selected article or comparison.")
    if not articles:
        raise ValueError("No analyzed articles were available for Q&A.")

    if ai_adapter and ai_adapter.enabled:
        ai_ans = ai_adapter.answer_question(question, articles)
        if ai_ans:
            return ai_ans

    q_terms = set(words(question))
    if not q_terms:
        q_terms = set(re.findall(r"[^\W\d_]{2,}|[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]", question.lower(), re.UNICODE))

    scored_passages: list[tuple[float, dict[str, Any], str]] = []
    for article in articles:
        for sentence in split_sentences(article.get("article_text", "")):
            s_terms = set(words(sentence)) | set(
                re.findall(r"[^\W\d_]{2,}|[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]", sentence.lower(), re.UNICODE)
            )
            if not s_terms or not q_terms:
                continue
            overlap = len(q_terms & s_terms)
            if overlap == 0:
                continue
            score = overlap / math.sqrt(len(q_terms) * len(s_terms))
            scored_passages.append((score, article, sentence))

    scored_passages.sort(key=lambda row: row[0], reverse=True)
    top = [row for row in scored_passages[:3] if row[0] >= 0.14]
    if not top:
        return {
            "answered": False,
            "answer": (
                "The analyzed article text does not appear to contain enough matching information to answer that question."
            ),
            "citations": [],
            "method": "Extractive passage lookup (local fallback — configure an AI provider for synthesized Q&A)",
        }

    citations = [
        {"article_id": art["id"], "title": art["title"], "passage": sent}
        for _, art, sent in top
    ]
    summary_answer = " ".join(c["passage"] for c in citations[:2])
    return {
        "answered": True,
        "answer": f"Based on the matching passages in the analyzed text: {summary_answer}",
        "citations": citations,
        "method": "Extractive passage lookup (local fallback — configure an AI provider for synthesized Q&A)",
    }
