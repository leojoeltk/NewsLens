from __future__ import annotations

import csv
import io
import json
import os
import textwrap
from typing import Any


def _register_unicode_fonts() -> tuple[str, str, bool]:
    """Register Unicode-capable TTF fonts for ReportLab when available."""
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        candidates = [
            (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
            (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf"),
            ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ]
        for regular_path, bold_path in candidates:
            if os.path.isfile(regular_path):
                if "NewsLensUnicode" not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont("NewsLensUnicode", regular_path))
                bold_name = "NewsLensUnicode"
                if os.path.isfile(bold_path):
                    if "NewsLensUnicodeBold" not in pdfmetrics.getRegisteredFontNames():
                        pdfmetrics.registerFont(TTFont("NewsLensUnicodeBold", bold_path))
                    bold_name = "NewsLensUnicodeBold"
                return "NewsLensUnicode", bold_name, True
    except Exception:
        pass
    return "Helvetica", "Helvetica-Bold", False


def _safe_csv_cell(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def build_json_export(analyses: list[dict[str, Any]]) -> str:
    return json.dumps(analyses, ensure_ascii=False, indent=2)


def _trust_summary_fields(row: dict[str, Any]) -> tuple[str, str]:
    ta = row.get("trust_assessment") or (row.get("tone_evidence") or {}).get("trust_assessment")
    if isinstance(ta, dict):
        return str(ta.get("status_label") or "Insufficient information"), str(ta.get("coverage_label") or "")
    return f"{row.get('trust_score', 0)} / 100", "Legacy assessment"


def build_csv_export(analyses: list[dict[str, Any]]) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "id",
            "title",
            "source_name",
            "source_url",
            "summary",
            "summary_method",
            "tone_estimate",
            "transparency_score",
            "assessment_coverage",
            "language",
            "reading_minutes",
            "created_at",
            "favorite",
        ]
    )
    for row in analyses:
        score_label, coverage_label = _trust_summary_fields(row)
        writer.writerow(
            [
                _safe_csv_cell(row.get("id")),
                _safe_csv_cell(row.get("title")),
                _safe_csv_cell(row.get("source_name")),
                _safe_csv_cell(row.get("source_url")),
                _safe_csv_cell(row.get("summary")),
                _safe_csv_cell(row.get("summary_method")),
                _safe_csv_cell(row.get("tone")),
                _safe_csv_cell(score_label),
                _safe_csv_cell(coverage_label),
                _safe_csv_cell(row.get("language")),
                _safe_csv_cell(row.get("reading_minutes")),
                _safe_csv_cell(row.get("created_at")),
                _safe_csv_cell(row.get("favorite")),
            ]
        )
    return "\ufeff" + output.getvalue()


def build_pdf_report(article: dict[str, Any]) -> io.BytesIO:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter)
    _, height = letter
    y = height - 54
    font_reg, font_bold, has_unicode = _register_unicode_fonts()

    def write_block(value: str, font: str = "Helvetica", size: int = 10, gap: int = 14) -> None:
        nonlocal y
        mapped_font = font_bold if ("Bold" in font and has_unicode) else (font_reg if has_unicode else font)
        pdf.setFont(mapped_font, size)
        max_chars = 88 if size <= 10 else 68
        for raw_para in str(value or "").splitlines() or [""]:
            wrapped = textwrap.wrap(raw_para, width=max_chars) or [""]
            for line in wrapped:
                if y < 52:
                    pdf.showPage()
                    pdf.setFont(mapped_font, size)
                    y = height - 54
                safe_line = line if has_unicode else line.encode("latin-1", "replace").decode("latin-1")
                pdf.drawString(48, y, safe_line)
                y -= gap

    score_label, coverage_label = _trust_summary_fields(article)
    write_block("NewsLens | Intelligence Report", "Helvetica-Bold", 17, 24)
    write_block(article["title"], "Helvetica-Bold", 13, 18)
    write_block(
        f"Saved: {article['created_at']} | Source: {article.get('source_name', 'Pasted text')} | "
        f"Tone: {article['tone']} | Trust Score (transparency estimate): {score_label} ({coverage_label})",
        size=9,
        gap=14,
    )
    write_block(
        f"Language: {article['language']} | Reading time: {article['reading_minutes']} min | "
        f"Summary method: {article.get('summary_method', 'extractive')}",
        size=9,
        gap=18,
    )

    write_block("Summary", "Helvetica-Bold", 12, 16)
    write_block(article["summary"], gap=14)
    y -= 6

    write_block("Key points", "Helvetica-Bold", 12, 16)
    for point in article.get("key_points") or ["No key points extracted."]:
        write_block(f"- {point}", gap=14)
    y -= 6

    write_block(f"Trust Score (transparency estimate): {score_label} ({coverage_label})", "Helvetica-Bold", 12, 16)
    ta = article.get("trust_assessment") or (article.get("tone_evidence") or {}).get("trust_assessment")
    if isinstance(ta, dict) and isinstance(ta.get("signals"), list):
        for sig in ta["signals"]:
            pts = f"+{sig['points']}/{sig['weight']} pts" if sig.get("points") is not None else f"0/{sig['weight']} (not scored)"
            write_block(f"[{sig['status']}] {sig['title']} ({pts})", "Helvetica-Bold", 10, 13)
            write_block(f"  {sig.get('summary', '')}", size=9, gap=12)
            for ev in (sig.get("evidence") or [])[:3]:
                ev_line = f"  - {ev.get('label', '')}" + (f" ({ev['url']})" if ev.get("url") else "")
                write_block(ev_line, size=9, gap=12)
    else:
        for detail in article.get("trust_details") or []:
            normalized = str(detail).replace("✓", "[+]").replace("○", "[ ]")
            write_block(normalized, gap=13)
    y -= 6

    entities = article.get("entities") or {}
    write_block("Named entities", "Helvetica-Bold", 12, 16)
    if entities.get("available"):
        write_block(f"People: {', '.join(entities.get('people') or []) or 'None'}", gap=13)
        write_block(f"Organizations: {', '.join(entities.get('organizations') or []) or 'None'}", gap=13)
        write_block(f"Locations: {', '.join(entities.get('locations') or []) or 'None'}", gap=13)
    else:
        write_block(entities.get("message", "Named entity extraction unavailable."), gap=13)
    y -= 6

    write_block("Source & Disclaimer", "Helvetica-Bold", 12, 16)
    write_block(article.get("source_url") or "Pasted text (no source URL provided)", gap=14)
    write_block(
        "Automated analysis can be incomplete or wrong. Tone is a language signal, not political stance, "
        "bias, or factual accuracy. Trust Score is a rough transparency heuristic.",
        "Helvetica-Oblique",
        9,
        13,
    )

    pdf.save()
    buffer.seek(0)
    return buffer


def build_portfolio_pdf_report(
    analyses: list[dict[str, Any]],
    comparisons: list[dict[str, Any]] | None = None,
) -> io.BytesIO:
    """Build a multi-article + comparison ReportLab PDF report."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter)
    _, height = letter
    y = height - 54
    font_reg, font_bold, has_unicode = _register_unicode_fonts()

    def write_block(value: str, font: str = "Helvetica", size: int = 10, gap: int = 14) -> None:
        nonlocal y
        mapped_font = font_bold if ("Bold" in font and has_unicode) else (font_reg if has_unicode else font)
        pdf.setFont(mapped_font, size)
        max_chars = 88 if size <= 10 else 68
        for raw_para in str(value or "").splitlines() or [""]:
            wrapped = textwrap.wrap(raw_para, width=max_chars) or [""]
            for line in wrapped:
                if y < 52:
                    pdf.showPage()
                    pdf.setFont(mapped_font, size)
                    y = height - 54
                safe_line = line if has_unicode else line.encode("latin-1", "replace").decode("latin-1")
                pdf.drawString(48, y, safe_line)
                y -= gap

    write_block("NewsLens | Combined Intelligence Portfolio", "Helvetica-Bold", 17, 24)
    write_block(
        "Automated language estimates are not measures of factual truth, political bias, or publisher reliability. "
        "Inspect original articles and references directly.",
        "Helvetica-Oblique",
        9,
        15,
    )
    y -= 6

    if not analyses:
        write_block("No saved analyses included in this portfolio.", gap=14)
    for idx, article in enumerate(analyses[:50], start=1):
        score_label, coverage_label = _trust_summary_fields(article)
        write_block(f"{idx}. {article.get('title', 'Untitled article')}", "Helvetica-Bold", 12, 17)
        write_block(
            f"Source: {article.get('source_name', 'Pasted text')} | Saved: {str(article.get('created_at', ''))[:16]} | "
            f"Tone: {article.get('tone', 'Unavailable')} | Trust Score (transparency estimate): {score_label} ({coverage_label})",
            size=9,
            gap=13,
        )
        if article.get("source_url"):
            write_block(f"Original URL: {article['source_url']}", size=9, gap=13)
        write_block("Summary:", "Helvetica-Bold", 10, 14)
        write_block(str(article.get("summary") or "No summary."), gap=13)
        points = article.get("key_points") or []
        if points:
            write_block("Key points:", "Helvetica-Bold", 10, 14)
            for pt in points[:5]:
                write_block(f"- {pt}", gap=13)
        research = article.get("research")
        if isinstance(research, dict):
            write_block(
                f"Publisher evidence ({research.get('rating', 'Insufficient evidence')}): "
                f"{research.get('coverage', '')}",
                size=9,
                gap=13,
            )
            for ref in (research.get("evidence") or [])[:5]:
                write_block(
                    f"  * [{ref.get('category', 'Reference')}] {ref.get('title', '')} ({ref.get('url', '')})",
                    size=9,
                    gap=12,
                )
        y -= 8

    if comparisons:
        write_block("Saved Multi-Source Comparisons", "Helvetica-Bold", 13, 18)
        for comp in comparisons[:20]:
            if isinstance(comp, dict) and comp.get("names"):
                write_block(
                    f"- {' vs '.join(str(n) for n in comp['names'])} "
                    f"(overlap {comp.get('avg', 'N/A')}%)",
                    gap=13,
                )
            else:
                write_block(
                    f"- {comp.get('title', 'Comparison')} ({str(comp.get('created_at', ''))[:10]})",
                    gap=13,
                )

    pdf.save()
    buffer.seek(0)
    return buffer
