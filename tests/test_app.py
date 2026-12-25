from __future__ import annotations

import json
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import create_app
from newslens.config import AppConfig
from newslens.extractor import _robots_allows, build_google_news_rss_url, host_label, validate_public_url
from newslens.research import research_publisher


def make_config(db_path: Path, supabase_url: str = "", supabase_key: str = "") -> AppConfig:
    return AppConfig(
        secret_key="test-secret-key",
        debug=False,
        db_path=db_path,
        supabase_url=supabase_url,
        supabase_anon_key=supabase_key,
        ai_provider="none",
        ai_api_key="",
        ai_model="",
        ai_base_url="",
        ai_timeout_seconds=10,
        spacy_model="en_core_web_sm",
    )


def extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf-token"\s+content="([^"]+)"', html)
    if not match:
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match, "CSRF token not found in HTML"
    return match.group(1)


class NewsLensTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test.sqlite3"
        self.app = create_app(make_config(self.db_path))
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _csrf(self) -> str:
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        return extract_csrf(res.get_data(as_text=True))

    def test_home_and_about_render(self) -> None:
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("News", home.get_data(as_text=True))

        about = self.client.get("/about")
        self.assertEqual(about.status_code, 200)
        self.assertIn("How NewsLens works", about.get_data(as_text=True))

    def test_csrf_required_on_post(self) -> None:
        res = self.client.post("/age", data={"age": "adult"})
        self.assertEqual(res.status_code, 302)
        api_res = self.client.post("/api/qa", json={"question": "test", "analysis_id": 1})
        self.assertEqual(api_res.status_code, 403)

    def test_ssrf_protection_rejects_local_urls(self) -> None:
        for bad in (
            "http://127.0.0.1/article",
            "http://localhost:5000/secret",
            "http://169.254.169.254/latest/meta-data",
            "file:///etc/passwd",
            "http://internal.local/news",
        ):
            with self.assertRaises(ValueError):
                validate_public_url(bad)

    def test_analyze_paste_ignores_leftover_url_and_builds_highlights_and_qa(self) -> None:
        token = self._csrf()
        sample_article = (
            "According to the Department of Energy report published on March 14, 2026, solar capacity grew by 28% "
            "across regional grids. Researchers confirmed that battery storage costs fell by 15% over two years. "
            "Officials said the transition improved reliability during peak summer demand and created thousands of jobs."
        )
        res = self.client.post(
            "/analyze",
            data={
                "csrf_token": token,
                "input_mode": "text",
                "url": "http://127.0.0.1/should-be-ignored",
                "title": "=SUM(1,2) Regional solar grid expands",
                "article_text": sample_article,
            },
        )
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("EXTRACTIVE FREQUENCY SUMMARY", html.upper())
        self.assertIn("March 14, 2026", html)
        self.assertIn("hl-sentence", html)

        # Explain sentence API
        exp = self.client.post(
            "/api/explain-sentence",
            headers={"X-CSRF-Token": token},
            json={"analysis_id": 1, "sentence_index": 0},
        )
        self.assertEqual(exp.status_code, 200)
        exp_data = exp.get_json()
        self.assertIn("explanation", exp_data)
        self.assertIn("caveat", exp_data)

        # Grounded Q&A API (answerable)
        qa_yes = self.client.post(
            "/api/qa",
            headers={"X-CSRF-Token": token},
            json={"analysis_id": 1, "question": "How much did solar capacity grow?"},
        )
        self.assertEqual(qa_yes.status_code, 200)
        qa_yes_data = qa_yes.get_json()
        self.assertTrue(qa_yes_data["answered"])
        self.assertTrue(qa_yes_data["citations"])

        # Grounded Q&A API (unanswerable)
        qa_no = self.client.post(
            "/api/qa",
            headers={"X-CSRF-Token": token},
            json={"analysis_id": 1, "question": "What is the recipe for chocolate cake?"},
        )
        self.assertEqual(qa_no.status_code, 200)
        self.assertFalse(qa_no.get_json()["answered"])

        # Exports (CSV formula sanitization + JSON + PDF)
        csv_res = self.client.get("/export.csv")
        self.assertEqual(csv_res.status_code, 200)
        self.assertIn("'=SUM(1,2)", csv_res.get_data(as_text=True))

        json_res = self.client.get("/export.json")
        self.assertEqual(json_res.status_code, 200)
        exported = json.loads(json_res.get_data(as_text=True))
        self.assertEqual(len(exported), 1)

        pdf_res = self.client.get("/report/1.pdf")
        self.assertEqual(pdf_res.status_code, 200)
        self.assertTrue(pdf_res.data.startswith(b"%PDF"))

    def test_multilingual_analysis_comparison_qa_and_ui_languages(self) -> None:
        token = self._csrf()
        spanish_text = (
            "Según el informe publicado hoy en Madrid, las energías renovables alcanzaron un récord histórico "
            "durante el último trimestre. Los investigadores señalaron que la inversión pública impulsó nuevos proyectos "
            "solares y eólicos en varias provincias del país con grandes beneficios."
        )
        res = self.client.post(
            "/analyze",
            data={
                "csrf_token": token,
                "input_mode": "text",
                "title": "Energía renovable en España",
                "article_text": spanish_text,
            },
        )
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("Spanish", html)
        self.assertIn("Universal readability estimate", html)
        self.assertIn("multilingual-lexicon", html)

        # Hindi (Devanagari) articles: extractive summary, keywords, comparison, Q&A, PDF
        hindi_1 = self.client.post(
            "/api/analyze",
            headers={"X-CSRF-Token": token},
            json={
                "title": "सौर ऊर्जा विस्तार योजना",
                "text": (
                    "रिपोर्ट के अनुसार 2026 में भारत में सौर ऊर्जा उत्पादन में रिकॉर्ड वृद्धि हुई। "
                    "मंत्रालय ने बताया कि नई परियोजनाओं से बिजली लागत में 18 प्रतिशत की गिरावट आई। "
                    "विशेषज्ञों ने स्वच्छ ऊर्जा सुधार का स्वागत किया।"
                ),
            },
        )
        self.assertEqual(hindi_1.status_code, 200)
        h1 = hindi_1.get_json()["article"]
        self.assertTrue(h1["keywords"])
        self.assertEqual(h1["language_code"], "hi")

        hindi_2 = self.client.post(
            "/api/analyze",
            headers={"X-CSRF-Token": token},
            json={
                "title": "सौर परियोजना लागत समीक्षा",
                "text": (
                    "अध्ययन के अनुसार भारत में सौर ऊर्जा संयंत्रों की कुल लागत 450 करोड़ रुपये तक पहुंच सकती है। "
                    "आलोचकों ने कहा कि ग्रिड विस्तार में देरी एक बड़ी समस्या है।"
                ),
            },
        )
        self.assertEqual(hindi_2.status_code, 200)
        h2 = hindi_2.get_json()["article"]

        comp_hi = self.client.post(
            "/api/compare",
            headers={"X-CSRF-Token": token},
            json={"ids": [h1["id"], h2["id"]]},
        )
        self.assertEqual(comp_hi.status_code, 200)
        self.assertTrue(comp_hi.get_json()["comparison"]["common_terms"])

        qa_hi = self.client.post(
            "/api/qa",
            headers={"X-CSRF-Token": token},
            json={"analysis_id": h1["id"], "question": "बिजली लागत में कितने प्रतिशत की गिरावट आई?"},
        )
        self.assertEqual(qa_hi.status_code, 200)
        self.assertTrue(qa_hi.get_json()["answered"])

        # Japanese (CJK unspaced script) analysis & Q&A
        ja_res = self.client.post(
            "/api/analyze",
            headers={"X-CSRF-Token": token},
            json={
                "title": "再生可能エネルギー拡大",
                "text": (
                    "政府の報告によると、2026年に国内の太陽光発電容量が大幅に拡大した。"
                    "専門家は発電コストが低下し、環境改善に成功したと指摘している。"
                    "新しい蓄電池設備は来年から運用を開始する予定だ。"
                ),
            },
        )
        self.assertEqual(ja_res.status_code, 200)
        ja_art = ja_res.get_json()["article"]
        self.assertTrue(ja_art["keywords"])
        self.assertGreaterEqual(len(ja_art["highlights"]), 2)

        # PDF export succeeds with Unicode text
        pdf_hi = self.client.get(f"/report/{h1['id']}.pdf")
        self.assertEqual(pdf_hi.status_code, 200)
        self.assertTrue(pdf_hi.data.startswith(b"%PDF"))

        # Google News RSS localized edition URLs
        es_rss = build_google_news_rss_url("energía solar", lang="es")
        self.assertIn("hl=es", es_rss)
        self.assertIn("gl=ES", es_rss)

        # Website UI language switcher (Arabic RTL + Hindi + reset to English)
        ar_res = self.client.post(
            "/language",
            data={"csrf_token": token, "lang": "ar", "next": "/"},
            follow_redirects=True,
        )
        self.assertEqual(ar_res.status_code, 200)
        ar_html = ar_res.get_data(as_text=True)
        self.assertIn('lang="ar" dir="rtl"', ar_html)
        self.assertIn("ذكاء إعلامي متعدد اللغات", ar_html)

        hi_ui = self.client.post(
            "/language",
            data={"csrf_token": token, "lang": "hi", "next": "/"},
            follow_redirects=True,
        )
        self.assertIn("बहुभाषी समाचार विश्लेषण", hi_ui.get_data(as_text=True))

        self.client.post("/language", data={"csrf_token": token, "lang": "en", "next": "/"})

    def test_under_18_restriction_across_analysis_comparison_and_exports(self) -> None:
        token = self._csrf()
        sensitive_text = (
            "Police investigated a reported mass shooting incident downtown on April 2, 2026. "
            "Officials said witnesses provided statements and emergency responders secured the area quickly."
        )
        normal_text = (
            "City transit officials announced on April 3, 2026 that electric buses will serve 12 additional routes. "
            "A recent study showed ridership increased by 19% after contactless fare readers were installed."
        )

        # Blocked when under 18
        blocked = self.client.post(
            "/analyze",
            data={"csrf_token": token, "input_mode": "text", "title": "Incident", "article_text": sensitive_text},
        )
        self.assertEqual(blocked.status_code, 403)

        # Enable 18+ mode and create both articles + comparison
        self.client.post("/age", data={"csrf_token": token, "age": "adult"})
        self.client.post(
            "/analyze",
            data={"csrf_token": token, "input_mode": "text", "title": "Sensitive Report", "article_text": sensitive_text},
        )
        self.client.post(
            "/analyze",
            data={"csrf_token": token, "input_mode": "text", "title": "Transit Report", "article_text": normal_text},
        )
        comp = self.client.post(
            "/compare",
            data={"csrf_token": token, "ids": ["1", "2"]},
            follow_redirects=False,
        )
        self.assertEqual(comp.status_code, 302)
        self.assertEqual(self.client.get("/comparison/1").status_code, 200)

        # Switch back to Under 18 -> sensitive article AND comparison containing it must be blocked
        self.client.post("/age", data={"csrf_token": token, "age": "minor"})
        self.assertEqual(self.client.get("/article/1").status_code, 403)
        self.assertEqual(self.client.get("/comparison/1").status_code, 403)
        self.assertEqual(self.client.get("/report/1.pdf").status_code, 403)

        qa_blocked = self.client.post(
            "/api/qa",
            headers={"X-CSRF-Token": token},
            json={"comparison_id": 1, "question": "What happened?"},
        )
        self.assertEqual(qa_blocked.status_code, 403)

        home_html = self.client.get("/").get_data(as_text=True)
        self.assertNotIn("Sensitive Report", home_html)
        self.assertIn("Transit Report", home_html)

    def test_compare_multiple_articles_and_qa(self) -> None:
        token = self._csrf()
        art_a = (
            "According to city budget records on May 10, 2026, the bridge repair project costs 42 million dollars. "
            "Engineers reported that lane closures will last 14 months while steel supports are replaced."
        )
        art_b = (
            "According to an independent audit on May 10, 2026, the bridge repair project could reach 58 million dollars. "
            "Officials confirmed that lane closures may extend to 18 months because of supply delays."
        )
        self.client.post("/analyze", data={"csrf_token": token, "input_mode": "text", "title": "Bridge A", "article_text": art_a})
        self.client.post("/analyze", data={"csrf_token": token, "input_mode": "text", "title": "Bridge B", "article_text": art_b})

        comp = self.client.post("/compare", data={"csrf_token": token, "ids": ["1", "2"]}, follow_redirects=True)
        self.assertEqual(comp.status_code, 200)
        html = comp.get_data(as_text=True)
        self.assertIn("Pairwise similarity heatmap", html)
        self.assertIn("Discrepancy alerts", html)
        self.assertIn("Media-perspective fingerprints", html)

        qa = self.client.post(
            "/api/qa",
            headers={"X-CSRF-Token": token},
            json={"comparison_id": 1, "question": "What are the reported costs for the bridge repair project?"},
        )
        self.assertEqual(qa.status_code, 200)
        self.assertTrue(qa.get_json()["answered"])

    def test_supabase_auth_gates_unauthenticated_requests(self) -> None:
        sb_app = create_app(
            make_config(
                self.db_path,
                supabase_url="https://example.supabase.co",
                supabase_key="anon-key-placeholder",
            )
        )
        sb_client = sb_app.test_client()
        home = sb_client.get("/")
        self.assertEqual(home.status_code, 200)
        html = home.get_data(as_text=True)
        self.assertIn("Sign in to NewsLens", html)
        self.assertNotIn("SERVICE_ROLE", html)

        token = extract_csrf(html)
        self.assertEqual(sb_client.get("/api/dashboard").status_code, 401)
        self.assertEqual(
            sb_client.post("/api/qa", headers={"X-CSRF-Token": token}, json={"question": "hi", "analysis_id": 1}).status_code,
            401,
        )

    def test_legacy_sqlite_database_migration(self) -> None:
        legacy_db = Path(self.tmpdir.name) / "legacy.sqlite3"
        conn = sqlite3.connect(legacy_db)
        try:
            with conn:
                conn.execute(
                    """CREATE TABLE analyses (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, source_url TEXT,
                        article_text TEXT NOT NULL, summary TEXT NOT NULL, tone TEXT NOT NULL,
                        tone_strength REAL NOT NULL, trust_score INTEGER NOT NULL, trust_details TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )"""
                )
                conn.execute(
                    """INSERT INTO analyses (title, source_url, article_text, summary, tone, tone_strength, trust_score, trust_details, created_at)
                       VALUES ('Legacy Story', 'https://example.com/a', 'Legacy body text.', 'Legacy summary.', 'Neutral', 0.05, 50, '✓ Check', '2026-01-01T00:00')"""
                )
        finally:
            conn.close()
        migrated_app = create_app(make_config(legacy_db))
        client = migrated_app.test_client()
        res = client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("Legacy Story", res.get_data(as_text=True))
        self.assertEqual(client.get("/article/1").status_code, 200)

    def test_showcase_studio_health_and_demo_seed_flow(self) -> None:
        showcase = self.client.get("/showcase")
        self.assertEqual(showcase.status_code, 200)
        self.assertIn("Different framing", showcase.get_data(as_text=True))

        studio = self.client.get("/studio")
        self.assertEqual(studio.status_code, 200)
        self.assertIn("NewsLens Studio", studio.get_data(as_text=True))

        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.get_json()["ok"])

        token = self._csrf()
        seed = self.client.post("/demo-seed", headers={"X-CSRF-Token": token}, json={})
        self.assertEqual(seed.status_code, 200)
        seed_data = seed.get_json()
        self.assertEqual(seed_data["count"], 3)

        history = self.client.get("/api/history")
        self.assertEqual(history.status_code, 200)
        hist_data = history.get_json()
        self.assertEqual(len(hist_data["articles"]), 3)
        self.assertTrue(hist_data["articles"][0]["tone_evidence"]["signal_words"])

        comp = self.client.post(
            "/api/compare",
            headers={"X-CSRF-Token": token},
            json={"ids": seed_data["created_ids"]},
        )
        self.assertEqual(comp.status_code, 200)
        comp_data = comp.get_json()
        self.assertIn("comparison", comp_data)
        self.assertTrue(comp_data["comparison"]["review_items"])

        portfolio_pdf = self.client.get("/export.pdf")
        self.assertEqual(portfolio_pdf.status_code, 200)
        self.assertTrue(portfolio_pdf.data.startswith(b"%PDF"))

        api_pdf = self.client.post("/api/report", headers={"X-CSRF-Token": token}, json={})
        self.assertEqual(api_pdf.status_code, 200)
        self.assertTrue(api_pdf.data.startswith(b"%PDF"))

    def test_api_analyze_favorite_feedback_delete_and_research(self) -> None:
        token = self._csrf()
        res = self.client.post(
            "/api/analyze",
            headers={"X-CSRF-Token": token},
            json={
                "title": "Clean Transit Update",
                "url": "https://www.example-news.org/transit-plan",
                "text": (
                    "Officials praise the new transit plan as a strong and clean success for commuters. "
                    "According to the Department of Transport report, ridership grew 22 percent in 2025."
                ),
            },
        )
        self.assertEqual(res.status_code, 200)
        article = res.get_json()["article"]
        self.assertEqual(article["source_name"], "example-news.org")
        aid = article["id"]

        fav = self.client.post(f"/api/favorite/{aid}", headers={"X-CSRF-Token": token})
        self.assertEqual(fav.status_code, 200)
        self.assertTrue(fav.get_json()["favorite"])

        fb = self.client.post(
            "/api/feedback",
            headers={"X-CSRF-Token": token},
            json={"analysis_id": aid, "kind": "helpful", "note": "Clear summary"},
        )
        self.assertEqual(fb.status_code, 200)

        # Publisher research rejects local/private domains and reports unconfigured state honestly
        bad_res = self.client.post(
            "/api/publisher-research",
            headers={"X-CSRF-Token": token},
            json={"url": "http://127.0.0.1/news"},
        )
        self.assertEqual(bad_res.status_code, 400)

        unconf = self.client.post(
            "/api/publisher-research",
            headers={"X-CSRF-Token": token},
            json={"url": "https://www.example-news.org/article"},
        )
        self.assertEqual(unconf.status_code, 200)
        research = unconf.get_json()["research"]
        self.assertEqual(research["status"], "not_configured")
        self.assertEqual(research["rating"], "Insufficient evidence")

        with patch("newslens.research._brave_search", return_value=[{"title": "Editorial Standards", "url": "https://example-news.org/ethics", "description": "Policy page"}]):
            configured = research_publisher("https://www.example-news.org/story", api_key="test-key")
        self.assertEqual(configured["status"], "references_found")
        self.assertEqual(len(configured["evidence"]), 1)

        deleted = self.client.delete(f"/api/article/{aid}", headers={"X-CSRF-Token": token})
        self.assertEqual(deleted.status_code, 200)

    def test_robots_rules_and_contact_endpoint(self) -> None:
        robots = "User-agent: *\nDisallow: /private/\nAllow: /private/public-story\n"
        self.assertFalse(_robots_allows(robots, "https://example.com/private/secret"))
        self.assertTrue(_robots_allows(robots, "https://example.com/private/public-story"))
        self.assertTrue(_robots_allows(robots, "https://example.com/news/item"))
        self.assertEqual(host_label("https://www.reuters.com/world/"), "reuters.com")

        token = self._csrf()
        bad_contact = self.client.post(
            "/api/contact",
            headers={"X-CSRF-Token": token},
            json={"name": "Ada", "email": "not-an-email", "message": "Hello"},
        )
        self.assertEqual(bad_contact.status_code, 400)

        with patch("app.BASE_DIR", Path(self.tmpdir.name)):
            good_contact = self.client.post(
                "/api/contact",
                headers={"X-CSRF-Token": token},
                json={"name": "Ada Lovelace", "email": "ada@example.com", "message": "Great framing tool!"},
            )
            self.assertEqual(good_contact.status_code, 200)
            self.assertTrue(good_contact.get_json()["ok"])
            log_file = Path(self.tmpdir.name) / "data" / "contact.jsonl"
            self.assertTrue(log_file.is_file())
            self.assertIn("Ada Lovelace", log_file.read_text(encoding="utf-8"))

    def test_related_story_compare_fallback_and_dashboard_counts(self) -> None:
        token = self._csrf()
        related_stories = [
            {
                "title": "City transit audit raises cost questions",
                "url": "https://metro-watch.example.org/transit-audit",
                "description": "Audit estimates higher costs.",
                "source": "Metro Watch",
                "date": "2026-06-01",
                "image_url": "",
                "sensitive": False,
            },
            {
                "title": "Commuters welcome rail expansion",
                "url": "https://civic-daily.example.com/rail-expansion",
                "description": "Commuters react.",
                "source": "Civic Daily",
                "date": "2026-06-01",
                "image_url": "",
                "sensitive": False,
            },
        ]

        # 1. Analyze base article with mocked Google News RSS related stories
        with patch("app.news_search", return_value=related_stories):
            res = self.client.post(
                "/analyze",
                data={
                    "csrf_token": token,
                    "input_mode": "text",
                    "title": "City approves rail plan",
                    "article_text": (
                        "City officials approved a 42 million dollar rail expansion on June 1, 2026. "
                        "Planners expect the project to cut commute times by 15 percent over three years."
                    ),
                },
            )
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("Analyze &amp; Compare", html)
        self.assertIn("Not yet compared", html)

        # Related headlines alone must NOT count as analyzed or compared
        dash_before = self.client.get("/api/dashboard").get_json()
        self.assertEqual(dash_before["total"], 1)
        self.assertEqual(dash_before["compared"], 0)
        self.assertEqual(dash_before["saved_comparisons"], 0)
        self.assertEqual(dash_before["coverage_diversity"]["distinct_sources"], 0)

        # 2. If publisher blocks extraction, /compare-related offers paste-text fallback
        with patch("app.extract_article", side_effect=ValueError("This publisher blocked automated reading (HTTP 403).")):
            blocked_rel = self.client.post(
                "/compare-related",
                data={
                    "csrf_token": token,
                    "base_id": "1",
                    "url": "https://metro-watch.example.org/transit-audit",
                    "title": "City transit audit raises cost questions",
                    "source_name": "Metro Watch",
                },
            )
        self.assertEqual(blocked_rel.status_code, 400)
        blocked_html = blocked_rel.get_data(as_text=True)
        self.assertIn("This publisher blocked automated reading (HTTP 403).", blocked_html)
        self.assertIn("related-fallback-card", blocked_html)
        self.assertIn("Analyze pasted text &amp; compare", blocked_html)

        # 3. JSON /api/compare-related returns 422 + fallback_available when extraction fails
        with patch("app.extract_article", side_effect=ValueError("robots.txt disallows path")):
            api_blocked = self.client.post(
                "/api/compare-related",
                headers={"X-CSRF-Token": token},
                json={
                    "base_id": 1,
                    "url": "https://metro-watch.example.org/transit-audit",
                    "title": "City transit audit raises cost questions",
                    "source_name": "Metro Watch",
                },
            )
        self.assertEqual(api_blocked.status_code, 422)
        self.assertTrue(api_blocked.get_json()["fallback_available"])

        # 4. Successful related extraction saves both article & comparison and links to comparison
        extracted_payload = {
            "title": "City transit audit raises cost questions",
            "text": (
                "An independent audit on June 1, 2026 warned that the rail expansion could cost 65 million dollars. "
                "Critics said delays may extend construction by 18 months."
            ),
            "author": "Reporter",
            "published_at": "2026-06-01",
            "source_name": "metro-watch.example.org",
        }
        with patch("app.extract_article", return_value=extracted_payload):
            comp_rel = self.client.post(
                "/compare-related",
                data={
                    "csrf_token": token,
                    "base_id": "1",
                    "url": "https://metro-watch.example.org/transit-audit",
                    "title": "City transit audit raises cost questions",
                    "source_name": "Metro Watch",
                },
                follow_redirects=True,
            )
        self.assertEqual(comp_rel.status_code, 200)
        comp_html = comp_rel.get_data(as_text=True)
        self.assertIn("Saved comparison #1 created", comp_html)
        self.assertIn("/article/1", comp_html)
        self.assertIn("/article/2", comp_html)

        # 5. Paste-text fallback via /api/compare-related also succeeds
        api_fallback_ok = self.client.post(
            "/api/compare-related",
            headers={"X-CSRF-Token": token},
            json={
                "base_id": 1,
                "url": "https://civic-daily.example.com/rail-expansion",
                "title": "Commuters welcome rail expansion",
                "source_name": "Civic Daily",
                "text": (
                    "Commuters across the east corridor praised the 42 million dollar rail expansion plan on June 2, 2026. "
                    "Transit advocates expect faster service for thousands of riders."
                ),
            },
        )
        self.assertEqual(api_fallback_ok.status_code, 200)
        fb_json = api_fallback_ok.get_json()
        self.assertTrue(fb_json["ok"])
        self.assertEqual(fb_json["comparison_id"], 2)
        self.assertEqual(fb_json["comparison_url"], "/comparison/2?created=1")

        # 6. Under-18 sensitive restriction blocks related comparison without saving
        with patch(
            "app.extract_article",
            return_value={
                "title": "Sensitive Incident",
                "text": (
                    "Police investigated a reported mass shooting near the transit station on June 3, 2026. "
                    "Witnesses gave statements and officers secured the perimeter."
                ),
                "author": "",
                "published_at": "",
                "source_name": "alert.example.net",
            },
        ):
            sens_rel = self.client.post(
                "/api/compare-related",
                headers={"X-CSRF-Token": token},
                json={
                    "base_id": 1,
                    "url": "https://alert.example.net/incident",
                    "title": "Sensitive Incident",
                },
            )
        self.assertEqual(sens_rel.status_code, 403)

        # 7. Dashboard counts and article results comparison status reflect exact DB records
        dash_after = self.client.get("/api/dashboard").get_json()
        self.assertEqual(dash_after["total"], 3)
        self.assertEqual(dash_after["compared"], 3)
        self.assertEqual(dash_after["saved_comparisons"], 2)
        self.assertEqual(dash_after["coverage_diversity"]["distinct_sources"], 2)

        article1_html = self.client.get("/article/1").get_data(as_text=True)
        self.assertIn("Compared in <strong>2</strong> saved comparisons", article1_html)
        self.assertIn("with <strong>2</strong> other sources", article1_html)
        self.assertIn("/comparison/1", article1_html)
        self.assertIn("/comparison/2", article1_html)
        self.assertIn("related-coverage", article1_html)
        self.assertIn("Related saved articles in your history", article1_html)

        # 8. Live related endpoint works on saved articles and respects keyword fallback
        with patch("app.news_search", return_value=related_stories) as mock_search:
            rel_api = self.client.get("/api/related/1")
            self.assertEqual(rel_api.status_code, 200)
            self.assertEqual(len(rel_api.get_json()["stories"]), 2)
            self.assertTrue(mock_search.called)

        # Pasted article without title uses extracted keywords for related search
        with patch("app.news_search", return_value=related_stories) as mock_search:
            no_title = self.client.post(
                "/analyze",
                data={
                    "csrf_token": token,
                    "input_mode": "text",
                    "title": "",
                    "article_text": (
                        "Geothermal turbines generated record renewable electricity across regional power stations "
                        "during winter grid operations according to utility engineers."
                    ),
                },
            )
        self.assertEqual(no_title.status_code, 200)
        self.assertIn("related-coverage", no_title.get_data(as_text=True))
        called_query = mock_search.call_args[0][0]
        self.assertNotEqual(called_query, "Pasted article")
        self.assertTrue(len(called_query) > 0)

    def test_evidence_based_trust_score_signals_and_insufficient_info(self) -> None:
        token = self._csrf()

        # 1. Plain paste with no URL / links / policy / other analyzed articles -> Insufficient information (2 of 5)
        paste_res = self.client.post(
            "/analyze",
            data={
                "csrf_token": token,
                "input_mode": "text",
                "title": "Regional grid expansion",
                "article_text": (
                    "According to energy planners on June 10, 2026, solar battery capacity rose 30 percent across the grid. "
                    "\"Grid reliability improved significantly during peak summer demand,\" spokesperson Maya Patel said."
                ),
            },
        )
        self.assertEqual(paste_res.status_code, 200)
        paste_html = paste_res.get_data(as_text=True)
        self.assertIn("Insufficient information", paste_html)
        self.assertIn("2 of 5 signals assessed", paste_html)
        self.assertIn("Unable to assess", paste_html)

        # 2. Extracted HTML article with author, publisher, date, quotes, evidence links, and policy links -> 4 of 5 assessed
        extracted_main = {
            "title": "Solar storage report released",
            "text": (
                "According to the Energy Grid Commission report released on June 12, 2026, battery storage capacity "
                "expanded by 35 percent across regional substations. \"New inverters cut peak outages in half,\" "
                "commission director Elena Ruiz confirmed in the official filing."
            ),
            "author": "Jordan Lee",
            "published_at": "2026-06-12",
            "source_name": "civic-energy.org",
            "evidence_links": [
                {"label": "Energy Grid Commission 2026 Report (PDF)", "url": "https://energy.gov/reports/grid-2026.pdf"}
            ],
            "policy_links": [
                {"label": "Editorial & Corrections Policy", "url": "https://civic-energy.org/corrections-policy"}
            ],
            "html_extracted": True,
        }
        with patch("app.extract_article", return_value=extracted_main):
            art_a = self.client.post(
                "/api/analyze",
                headers={"X-CSRF-Token": token},
                json={"url": "https://civic-energy.org/solar-storage"},
            )
        self.assertEqual(art_a.status_code, 200)
        a_data = art_a.get_json()["article"]
        a_ta = a_data["trust_assessment"]
        self.assertTrue(a_ta["sufficient"])
        self.assertEqual(a_ta["assessed_count"], 4)
        self.assertEqual(a_ta["coverage_label"], "4 of 5 signals assessed")
        self.assertEqual(a_ta["display_score"], 75)  # 20 + 20 + 25 + 0 + 10

        # 3. Adding a syndicated / near-duplicate copy must NOT award Signal 4 corroboration points
        with patch(
            "app.extract_article",
            return_value={
                **extracted_main,
                "source_name": "reprint-wire.example.com",
                "evidence_links": [],
                "policy_links": [],
            },
        ):
            synd = self.client.post(
                "/api/analyze",
                headers={"X-CSRF-Token": token},
                json={"url": "https://reprint-wire.example.com/solar-storage-copy"},
            )
        self.assertEqual(synd.status_code, 200)
        a_page_after_synd = self.client.get(f"/article/{a_data['id']}").get_data(as_text=True)
        self.assertIn("4 of 5 signals assessed", a_page_after_synd)
        self.assertIn("syndicated/duplicate", a_page_after_synd)

        # 4. Adding an independent analyzed article corroborating claims upgrades Signal 4 to Found (5 of 5)
        indep = self.client.post(
            "/api/analyze",
            headers={"X-CSRF-Token": token},
            json={
                "title": "Independent grid analysis",
                "url": "https://metro-science.example.net/grid-study",
                "source": "metro-science.example.net",
                "text": (
                    "Energy Grid Commission figures published June 12, 2026 confirm battery storage capacity expanded "
                    "by 35 percent across regional substations. Independent engineers reported that new inverters cut "
                    "peak outages in half during summer demand."
                ),
            },
        )
        self.assertEqual(indep.status_code, 200)
        indep_id = indep.get_json()["article"]["id"]

        a_page_corroborated = self.client.get(f"/article/{a_data['id']}").get_data(as_text=True)
        self.assertIn("5 of 5 signals assessed", a_page_corroborated)
        self.assertIn(f"/article/{indep_id}", a_page_corroborated)
        self.assertIn("Trust Score (transparency estimate)", a_page_corroborated)
        self.assertIn("does not prove whether the article is true or false", a_page_corroborated)


if __name__ == "__main__":
    unittest.main()
