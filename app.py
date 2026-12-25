from __future__ import annotations

import json
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any

from flask import (
    Flask,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

from newslens.ai_provider import AIProviderAdapter
from newslens.auth import (
    AuthError,
    CurrentUser,
    get_csrf_token,
    sign_in,
    sign_out,
    sign_up,
    validate_csrf_token,
    verify_current_user,
)
from newslens.config import AppConfig, BASE_DIR, MAX_ARTICLE_CHARS, get_config
from newslens.db import StorageError, get_store
from newslens.extractor import clean_text, extract_article, host_label, is_sensitive, news_search, source_name_from_url
from newslens.i18n import NEWS_LANGUAGE_OPTIONS, RTL_LANGUAGES, UI_LANGUAGES, normalize_ui_lang, translate
from newslens.intelligence import (
    answer_question,
    build_article_comparison_status,
    build_dashboard_data,
    compare_articles,
)
from newslens.nlp import analyze_text, explain_sentence_local
from newslens.reports import build_csv_export, build_json_export, build_pdf_report, build_portfolio_pdf_report
from newslens.research import research_publisher
from newslens.trust import TRUST_WEIGHTS, assess_trust_score

DEMO_SAMPLES = [
    {
        "title": "Council backs Blue Line tram",
        "source_name": "Harbor Ledger",
        "text": (
            "Harbor City Council approved the Blue Line tram expansion on Tuesday, a move supporters hail as a "
            "strong step toward cleaner transport. Mayor Elena Marsh said the 12 km extension will cut commute "
            "times by 20 percent and create 3000 jobs. The project will cost 480 million dollars and open in 2029. "
            "Residents in Eastfield welcome the plan and praise the benefit to families."
        ),
    },
    {
        "title": "Tram vote ignores cost warnings",
        "source_name": "Metro Watch",
        "text": (
            "Harbor City Council approved the Blue Line tram expansion on Tuesday despite warnings from critics "
            "about rising cost and delay. Opposition councillor Raj Verma said the 12 km extension will cost "
            "710 million dollars, a risk to taxpayers. The Harbor Transit Authority admits the project may slip "
            "beyond 2029. Residents in Eastfield voiced concern and anger over years of construction disruption."
        ),
    },
    {
        "title": "Council votes 7-4 on tram line",
        "source_name": "Civic Brief",
        "text": (
            "The Harbor City Council voted 7 to 4 on Tuesday to approve the Blue Line tram expansion. The 12 km "
            "extension would connect Eastfield to the central station, according to the Harbor Transit Authority. "
            "Officials estimate a budget of 480 million dollars with completion expected in 2029. A public "
            "consultation will run through March 2027."
        ),
    },
]


def create_app(override_config: AppConfig | None = None) -> Flask:
    app = Flask(__name__)
    cfg = override_config or get_config()

    app.secret_key = cfg.secret_key
    app.config["MAX_CONTENT_LENGTH"] = 1_000_000
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["WTF_CSRF_ENABLED"] = True
    app.config["NEWSLENS_CONFIG"] = cfg

    store = get_store(cfg)
    store.init_db()
    ai_adapter = AIProviderAdapter(cfg)

    @app.teardown_appcontext
    def _close_db(_error=None) -> None:
        store.close()

    @app.context_processor
    def _inject_globals() -> dict[str, Any]:
        site_lang = normalize_ui_lang(session.get("ui_lang"))
        return {
            "csrf_token": get_csrf_token,
            "supabase_enabled": cfg.supabase_enabled,
            "ai_status": ai_adapter.describe(),
            "site_lang": site_lang,
            "site_dir": "rtl" if site_lang in RTL_LANGUAGES else "ltr",
            "t": lambda key: translate(site_lang, key),
            "ui_languages": UI_LANGUAGES,
            "news_languages": NEWS_LANGUAGE_OPTIONS,
            "trust_weights": TRUST_WEIGHTS,
        }

    @app.before_request
    def _enforce_csrf() -> Any:
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and app.config.get("WTF_CSRF_ENABLED", True):
            if not validate_csrf_token():
                if request.is_json or request.path.startswith("/api/"):
                    return jsonify({"error": "Invalid or missing CSRF token. Refresh the page and try again."}), 403
                flash("Your form session expired. Please try again.", "error")
                return redirect(url_for("home"))
        return None

    def current_user() -> CurrentUser | None:
        return verify_current_user(cfg)

    def require_user_or_redirect(anchor: str = "auth") -> CurrentUser | Response:
        user = current_user()
        if user is None:
            flash("Sign in with your NewsLens account to analyze, save, or export articles.", "error")
            return redirect(url_for("home", _anchor=anchor))
        return user

    def empty_dashboard() -> dict[str, Any]:
        return {
            "total": 0,
            "compared": 0,
            "saved_comparisons": 0,
            "avg_trust_score": 0,
            "tones": {},
            "sources": {},
            "keywords": {},
            "entities": {},
            "entity_mentions": [],
            "topics": [],
            "coverage_diversity": {
                "distinct_sources": 0,
                "pasted_only": 0,
                "tone_categories_used": 0,
                "top_source_share_pct": 0,
            },
            "recent_similarity": [],
        }

    def _visible_data(user: CurrentUser, adult: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        all_visible = store.list_analyses(user, include_sensitive=adult, limit=1000)
        all_comparisons = store.list_comparisons(user, include_sensitive=adult, limit=1000)
        if not adult:
            visible_ids = {int(a["id"]) for a in all_visible}
            all_comparisons = [
                comp
                for comp in all_comparisons
                if not comp.get("contains_sensitive")
                and all(int(aid) in visible_ids for aid in (comp.get("analysis_ids") or []))
            ]
        return all_visible, all_comparisons

    def _enrich_trust(
        article: dict[str, Any],
        other_articles: list[dict[str, Any]],
        publisher_research: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ta = assess_trust_score(
            article,
            other_articles=other_articles,
            publisher_research=publisher_research,
        )
        article["trust_assessment"] = ta
        article["trust_score"] = ta["score"]
        article["trust_details"] = ta["trust_details"]
        return article

    def template_context(**kwargs: Any) -> dict[str, Any]:
        user = current_user()
        adult = bool(session.get("adult", False))
        q = request.args.get("q", "")[:100]
        tone_filter = request.args.get("tone", "")
        fav_only = request.args.get("fav", "") == "1"

        all_visible: list[dict[str, Any]] = []
        all_comparisons: list[dict[str, Any]] = []
        if user is None:
            history: list[dict[str, Any]] = []
            comparisons: list[dict[str, Any]] = []
            dashboard = empty_dashboard()
            visible_count = 0
        else:
            try:
                all_visible, all_comparisons = _visible_data(user, adult)
                for row in all_visible:
                    _enrich_trust(row, all_visible)
                comparisons = all_comparisons[:25]
                dashboard = build_dashboard_data(all_visible, all_comparisons)
                visible_count = len(all_visible)
                if q or tone_filter or fav_only:
                    history = store.list_analyses(
                        user,
                        search=q,
                        tone=tone_filter,
                        favorite_only=fav_only,
                        include_sensitive=adult,
                        limit=100,
                    )
                    for row in history:
                        _enrich_trust(row, all_visible)
                else:
                    history = all_visible[:100]
            except StorageError:
                history = []
                comparisons = []
                dashboard = empty_dashboard()
                visible_count = 0
                flash("Could not load saved history from Supabase. Check your database migration and connection.", "error")

        active_res = kwargs.get("result")
        active_det = kwargs.get("detail")
        active_item = active_res if isinstance(active_res, dict) and not active_res.get("blocked") else active_det
        if user is not None and isinstance(active_item, dict) and active_item.get("id") is not None:
            _enrich_trust(active_item, all_visible)
        article_comparison_status = (
            build_article_comparison_status(int(active_item["id"]), all_visible, all_comparisons)
            if user is not None and isinstance(active_item, dict) and active_item.get("id") is not None
            else None
        )
        related_saved = (
            _find_related_saved(active_item, all_visible)
            if user is not None and isinstance(active_item, dict) and active_item.get("id") is not None
            else []
        )

        return {
            "user": user,
            "adult": adult,
            "history": history,
            "all_count": visible_count,
            "dashboard": dashboard,
            "history_query": q,
            "tone_filter": tone_filter,
            "fav_only": fav_only,
            "comparison_history": comparisons,
            "article_comparison_status": article_comparison_status,
            "related_saved": related_saved,
            "related_stories": None,
            "related_fallback": None,
            "comparison_created": False,
            **kwargs,
        }

    def _find_related_stories(
        title: str, keywords: list[dict[str, Any]], adult: bool, lang: str = "auto"
    ) -> list[dict[str, Any]]:
        clean_title = (title or "").strip()
        generic_titles = {"", "Pasted article", "Article from link", "Untitled article"}
        kw_query = " ".join(
            str(k.get("word") or "")
            for k in (keywords or [])[:4]
            if isinstance(k, dict) and k.get("word")
        ).strip()
        stories: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {"adult": adult}
        if lang and lang not in {"auto", "unknown"}:
            kwargs["lang"] = lang
        if clean_title and clean_title not in generic_titles:
            stories = news_search(clean_title, **kwargs)
        if not stories and kw_query:
            stories = news_search(kw_query, **kwargs)
        return stories

    def _find_related_saved(active_item: dict[str, Any], all_visible: list[dict[str, Any]]) -> list[dict[str, Any]]:
        active_id = int(active_item["id"])
        active_kws = {
            str(k.get("word") or "").lower()
            for k in (active_item.get("keywords") or [])
            if isinstance(k, dict) and k.get("word")
        }
        scored: list[tuple[int, dict[str, Any]]] = []
        for other in all_visible:
            if int(other["id"]) == active_id:
                continue
            other_kws = {
                str(k.get("word") or "").lower()
                for k in (other.get("keywords") or [])
                if isinstance(k, dict) and k.get("word")
            }
            overlap = len(active_kws & other_kws)
            if overlap >= 1:
                scored.append((overlap, other))
        scored.sort(key=lambda pair: (pair[0], int(pair[1]["id"])), reverse=True)
        return [item for _, item in scored[:3]]

    @app.get("/")
    def home():
        topic = request.args.get("topic", "")[:120]
        news_lang = request.args.get("news_lang", "auto")[:12]
        adult = bool(session.get("adult", False))
        if topic:
            discovery = (
                news_search(topic, adult=adult, lang=news_lang)
                if news_lang and news_lang != "auto"
                else news_search(topic, adult=adult)
            )
        else:
            discovery = []
        return render_template(
            "index.html",
            **template_context(
                result=None,
                topic=topic,
                news_lang=news_lang,
                discovery=discovery,
                comparison=None,
                detail=None,
            ),
        )

    @app.post("/language")
    def set_language():
        chosen = normalize_ui_lang(request.form.get("lang"))
        session["ui_lang"] = chosen
        next_path = request.form.get("next", "")
        if next_path.startswith("/") and not next_path.startswith("//"):
            return redirect(next_path)
        return redirect(url_for("home"))

    @app.get("/about")
    def about():
        user = current_user()
        return render_template("about.html", user=user, adult=bool(session.get("adult", False)))

    @app.get("/showcase")
    def showcase():
        return render_template("showcase.html")

    @app.get("/studio")
    def studio():
        user = current_user()
        return render_template(
            "studio.html",
            user=user,
            adult=bool(session.get("adult", False)),
            publisher_research_configured=bool(cfg.brave_search_api_key),
        )

    def _run_and_store_analysis(
        user: CurrentUser,
        input_mode: str,
        raw_url: str,
        raw_text: str,
        title: str,
        source_override: str = "",
    ) -> dict[str, Any]:
        author = ""
        published_at = ""
        source_url = ""
        source_name = source_override.strip()[:120] or "Pasted text"
        evidence_links: list[dict[str, str]] = []
        policy_links: list[dict[str, str]] = []
        html_extracted = False

        if input_mode == "url" or (not input_mode and raw_url and not raw_text):
            if not raw_url:
                raise ValueError("Enter a public article URL or switch to the Paste article tab.")
            source_url = raw_url
            extracted = extract_article(source_url)
            title = title or extracted["title"]
            text = extracted["text"]
            author = extracted["author"]
            published_at = extracted["published_at"]
            source_name = extracted["source_name"]
            evidence_links = list(extracted.get("evidence_links") or [])
            policy_links = list(extracted.get("policy_links") or [])
            html_extracted = bool(extracted.get("html_extracted", True))
        else:
            text = clean_text(raw_text)
            if not input_mode and raw_url:
                parsed = urllib.parse.urlparse(raw_url)
                if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
                    raise ValueError("Only public HTTP or HTTPS article links are supported.")
                source_url = raw_url
                source_name = host_label(raw_url) or source_name

        if len(text) < 80:
            raise ValueError("Paste at least 80 characters of article text or submit a valid public article link.")
        if len(text) > MAX_ARTICLE_CHARS:
            text = text[:MAX_ARTICLE_CHARS]

        sensitive = is_sensitive(f"{title} {text}")
        if sensitive and not session.get("adult", False):
            return {"blocked": True}

        if not title:
            title = "Pasted article"

        other_visible, _ = _visible_data(user, bool(session.get("adult", False)))
        analysis = analyze_text(
            text,
            title=title,
            source_url=source_url,
            author=author,
            published_at=published_at,
            spacy_model=cfg.spacy_model,
            ai_adapter=ai_adapter,
            source_name=source_name,
            other_articles=other_visible,
            evidence_links=evidence_links,
            policy_links=policy_links,
            html_extracted=html_extracted,
        )

        record = {
            "title": title,
            "source_url": source_url,
            "source_name": source_name,
            "author": author,
            "published_at": published_at,
            "article_text": analysis["text"],
            **analysis,
        }
        new_id = store.create_analysis(user, record)
        saved = store.get_analysis(user, new_id) or {"id": new_id, **record}
        return {
            "blocked": False,
            "id": new_id,
            "title": title,
            "source_url": source_url,
            "source_name": source_name,
            "author": author,
            "published_at": published_at,
            "article_text": analysis["text"],
            "created_at": saved.get("created_at", ""),
            "favorite": bool(saved.get("favorite", False)),
            **analysis,
        }

    @app.post("/auth/signup")
    def auth_signup():
        if not cfg.supabase_enabled:
            flash("Supabase Auth is not configured in .env; running in local device mode.", "info")
            return redirect(url_for("home"))
        email = request.form.get("email", "")
        password = request.form.get("password", "")
        try:
            res = sign_up(cfg, email, password)
            if res.get("access_token"):
                sign_in(cfg, email, password)
                flash("Account created and signed in.", "success")
            else:
                flash("Account created. Check your email to confirm before signing in.", "info")
        except AuthError as err:
            flash(str(err), "error")
        return redirect(url_for("home", _anchor="auth"))

    @app.post("/auth/signin")
    def auth_signin():
        if not cfg.supabase_enabled:
            flash("Supabase Auth is not configured in .env; running in local device mode.", "info")
            return redirect(url_for("home"))
        email = request.form.get("email", "")
        password = request.form.get("password", "")
        try:
            sign_in(cfg, email, password)
            flash("Signed in successfully.", "success")
        except AuthError as err:
            flash(str(err), "error")
        return redirect(url_for("home", _anchor="auth"))

    @app.post("/auth/signout")
    def auth_signout():
        sign_out(cfg)
        flash("Signed out.", "info")
        return redirect(url_for("home"))

    @app.post("/age")
    def set_age():
        session["adult"] = request.form.get("age") == "adult"
        flash(
            "18+ content setting enabled for this session (self-declared)."
            if session["adult"]
            else "Under-18 content protections are active.",
            "info",
        )
        return redirect(url_for("home"))

    @app.post("/analyze")
    def analyze():
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        user = maybe_user

        input_mode = request.form.get("input_mode", "").strip()
        raw_url = request.form.get("url", "").strip()
        raw_text = request.form.get("article_text", "").strip()
        title = request.form.get("title", "").strip()[:300]
        try:
            outcome = _run_and_store_analysis(
                user=user,
                input_mode=input_mode,
                raw_url=raw_url,
                raw_text=raw_text,
                title=title,
            )
            if outcome.get("blocked"):
                return (
                    render_template(
                        "index.html",
                        **template_context(
                            result={
                                "blocked": True,
                                "title": "Sensitive content restricted",
                                "message": (
                                    "This article matched sensitive-content keywords and is hidden because under-18 "
                                    "protections are on. Automated detection can miss or misclassify material."
                                ),
                            },
                            topic="",
                            discovery=[],
                            comparison=None,
                            detail=None,
                        ),
                    ),
                    403,
                )

            related = _find_related_stories(
                outcome["title"],
                outcome.get("keywords") or [],
                adult=bool(session.get("adult", False)),
                lang=outcome.get("language_code", "auto"),
            )
            result = {
                **outcome,
                "related": related,
            }
            return render_template(
                "index.html",
                **template_context(
                    result=result,
                    related_stories=related,
                    topic="",
                    discovery=[],
                    comparison=None,
                    detail=None,
                ),
            )
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("home", _anchor="analyzer"))
        except StorageError as error:
            flash(str(error), "error")
            return redirect(url_for("home", _anchor="analyzer"))
        except Exception:
            app.logger.exception("Article analysis failed")
            flash("Analysis could not be completed. Check your input and try again.", "error")
            return redirect(url_for("home", _anchor="analyzer"))

    @app.post("/compare")
    def compare():
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        user = maybe_user

        raw_ids = list(dict.fromkeys(request.form.getlist("ids")))
        if len(raw_ids) < 2 or len(raw_ids) > 5 or any(not val.isdigit() for val in raw_ids):
            flash("Select between two and five saved articles to compare.", "error")
            return redirect(url_for("home", _anchor="history"))

        ids = [int(val) for val in raw_ids]
        rows = store.get_analyses_by_ids(user, ids)
        by_id = {int(row["id"]): row for row in rows}
        if len(by_id) != len(ids):
            flash("One or more selected articles could not be found.", "error")
            return redirect(url_for("home", _anchor="history"))

        contains_sensitive = any(bool(item.get("sensitive_terms")) for item in by_id.values())
        if contains_sensitive and not session.get("adult", False):
            abort(403)

        articles = [by_id[aid] for aid in ids]
        report = compare_articles(articles, ai_adapter=ai_adapter)
        title = "Coverage comparison: " + ", ".join(a["title"] for a in articles[:2])
        comp_id = store.create_comparison(user, title, ids, report, contains_sensitive)
        return redirect(url_for("view_comparison", comparison_id=comp_id))

    def _compare_related_flow(
        user: CurrentUser,
        base_article: dict[str, Any],
        related_url: str,
        related_title: str = "",
        related_source: str = "",
        pasted_text: str = "",
    ) -> tuple[int, dict[str, Any], str]:
        adult = bool(session.get("adult", False))
        base_id = int(base_article["id"])
        pasted = pasted_text.strip()

        if pasted:
            outcome = _run_and_store_analysis(
                user=user,
                input_mode="",
                raw_url=related_url,
                raw_text=pasted,
                title=related_title,
                source_override=related_source,
            )
            if outcome.get("blocked"):
                raise PermissionError("This article matched sensitive-content keywords and is restricted under under-18 mode.")
            related_article = store.get_analysis(user, int(outcome["id"])) or outcome
        else:
            existing = next(
                (
                    item
                    for item in store.list_analyses(user, include_sensitive=adult, limit=500)
                    if item.get("source_url") == related_url and int(item.get("id", -1)) != base_id
                ),
                None,
            )
            if existing:
                related_article = existing
            else:
                outcome = _run_and_store_analysis(
                    user=user,
                    input_mode="url",
                    raw_url=related_url,
                    raw_text="",
                    title=related_title,
                    source_override=related_source,
                )
                if outcome.get("blocked"):
                    raise PermissionError("This related story matched sensitive-content keywords and is restricted under under-18 mode.")
                related_article = store.get_analysis(user, int(outcome["id"])) or outcome

        articles = [base_article, related_article]
        contains_sensitive = any(bool(item.get("sensitive_terms")) for item in articles)
        if contains_sensitive and not adult:
            raise PermissionError("This comparison includes sensitive content restricted under under-18 mode.")
        report = compare_articles(articles, ai_adapter=ai_adapter)
        comp_title = "Coverage comparison: " + ", ".join(item["title"] for item in articles[:2])
        comparison_id = store.create_comparison(
            user,
            comp_title,
            [int(item["id"]) for item in articles],
            report,
            contains_sensitive,
        )
        return comparison_id, related_article, comp_title

    @app.post("/compare-related")
    def compare_related():
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        user = maybe_user

        raw_base_id = request.form.get("base_id", "")
        related_url = request.form.get("url", "").strip()
        related_title = request.form.get("title", "").strip()[:300]
        related_source = request.form.get("source_name", "").strip()[:120]
        pasted_text = request.form.get("article_text", "").strip()
        if not raw_base_id.isdigit() or (not related_url and not pasted_text):
            flash("Choose a related article or paste article text to compare.", "error")
            return redirect(url_for("home", _anchor="history"))

        base_id = int(raw_base_id)
        base_article = store.get_analysis(user, base_id)
        if not base_article:
            abort(404)
        if base_article.get("sensitive_terms") and not session.get("adult", False):
            abort(403)
        if related_url and related_url == (base_article.get("source_url") or "") and not pasted_text:
            flash("Choose a related story from a different article link.", "error")
            return redirect(url_for("view_article", analysis_id=base_id))

        try:
            comparison_id, _related_article, _comp_title = _compare_related_flow(
                user=user,
                base_article=base_article,
                related_url=related_url,
                related_title=related_title,
                related_source=related_source,
                pasted_text=pasted_text,
            )
            flash("Related article analyzed and comparison saved.", "success")
            return redirect(url_for("view_comparison", comparison_id=comparison_id, created="1"))
        except PermissionError as err:
            flash(str(err), "error")
            return (
                render_template(
                    "index.html",
                    **template_context(
                        result=None,
                        topic="",
                        discovery=[],
                        comparison=None,
                        detail=base_article,
                    ),
                ),
                403,
            )
        except (ValueError, StorageError) as error:
            return (
                render_template(
                    "index.html",
                    **template_context(
                        result=None,
                        topic="",
                        discovery=[],
                        comparison=None,
                        detail=base_article,
                        related_fallback={
                            "base_id": base_id,
                            "url": related_url,
                            "title": related_title,
                            "source_name": related_source,
                            "error": str(error),
                        },
                    ),
                ),
                400,
            )
        except Exception:
            app.logger.exception("Related article comparison failed")
            return (
                render_template(
                    "index.html",
                    **template_context(
                        result=None,
                        topic="",
                        discovery=[],
                        comparison=None,
                        detail=base_article,
                        related_fallback={
                            "base_id": base_id,
                            "url": related_url,
                            "title": related_title,
                            "source_name": related_source,
                            "error": (
                                "Could not automatically extract that story. The publisher may block automated reading "
                                "or require JavaScript; paste the article text below to compare it."
                            ),
                        },
                    ),
                ),
                400,
            )

    @app.get("/comparison/<int:comparison_id>")
    def view_comparison(comparison_id: int):
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        user = maybe_user

        row = store.get_comparison(user, comparison_id)
        if not row:
            abort(404)
        adult = bool(session.get("adult", False))
        if row.get("contains_sensitive") and not adult:
            abort(403)
        # Double-check referenced articles in case older comparisons exist
        referenced = store.get_analyses_by_ids(user, [int(x) for x in (row.get("analysis_ids") or [])])
        if not adult and any(bool(a.get("sensitive_terms")) for a in referenced):
            abort(403)

        return render_template(
            "index.html",
            **template_context(
                result=None,
                topic="",
                discovery=[],
                comparison=row["report"],
                comparison_id=row["id"],
                comparison_title=row["title"],
                comparison_created=request.args.get("created") == "1",
                detail=None,
            ),
        )

    @app.get("/article/<int:analysis_id>")
    def view_article(analysis_id: int):
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        user = maybe_user

        article = store.get_analysis(user, analysis_id)
        if not article:
            abort(404)
        adult = bool(session.get("adult", False))
        if article.get("sensitive_terms") and not adult:
            abort(403)
        related_stories = (
            _find_related_stories(
                article["title"],
                article.get("keywords") or [],
                adult=adult,
                lang=article.get("language_code", "auto"),
            )
            if request.args.get("related") == "1"
            else None
        )
        return render_template(
            "index.html",
            **template_context(
                result=None,
                topic="",
                discovery=[],
                comparison=None,
                detail=article,
                related_stories=related_stories,
            ),
        )

    @app.post("/favorite/<int:analysis_id>")
    def favorite(analysis_id: int):
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        updated = store.toggle_favorite(maybe_user, analysis_id)
        if updated is None:
            abort(404)
        flash("Favorite updated.", "success")
        return redirect(url_for("home", _anchor="history"))

    @app.post("/delete/<int:analysis_id>")
    def delete_article(analysis_id: int):
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        if not store.delete_analysis(maybe_user, analysis_id):
            abort(404)
        flash("Article analysis deleted.", "info")
        return redirect(url_for("home", _anchor="history"))

    @app.post("/delete-all")
    def delete_all():
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        store.delete_all(maybe_user)
        flash("All your saved articles, comparisons, and feedback were deleted.", "info")
        return redirect(url_for("home", _anchor="history"))

    @app.post("/feedback/<int:analysis_id>")
    def feedback(analysis_id: int):
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        kind = request.form.get("kind", "").strip()
        allowed = {
            "helpful",
            "not_helpful",
            "incorrect_summary",
            "incorrect_tone",
            "incorrect_entities",
            "incorrect_trust",
            "incorrect_comparison",
            "other",
        }
        if kind not in allowed:
            flash("Choose a feedback type.", "error")
        elif store.add_feedback(maybe_user, analysis_id, kind, request.form.get("note", "")):
            flash("Thanks. Your feedback was saved.", "success")
        else:
            abort(404)
        return redirect(url_for("home", _anchor="history"))

    @app.get("/export.json")
    def export_json():
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        rows = store.list_analyses(maybe_user, include_sensitive=bool(session.get("adult", False)), limit=500)
        return Response(
            build_json_export(rows),
            mimetype="application/json",
            headers={"Content-Disposition": "attachment; filename=newslens-analyses.json"},
        )

    @app.get("/export.csv")
    def export_csv():
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        rows = store.list_analyses(maybe_user, include_sensitive=bool(session.get("adult", False)), limit=500)
        return Response(
            build_csv_export(rows),
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=newslens-analyses.csv"},
        )

    @app.get("/report/<int:analysis_id>.pdf")
    def report_pdf(analysis_id: int):
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        article = store.get_analysis(maybe_user, analysis_id)
        if not article:
            abort(404)
        adult = bool(session.get("adult", False))
        if article.get("sensitive_terms") and not adult:
            abort(403)
        other_visible, _ = _visible_data(maybe_user, adult)
        _enrich_trust(article, other_visible)
        try:
            buffer = build_pdf_report(article)
        except ImportError:
            flash("PDF export requires reportlab. Install requirements.txt and restart the app.", "error")
            return redirect(url_for("view_article", analysis_id=analysis_id))
        return send_file(
            buffer,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"newslens-analysis-{analysis_id}.pdf",
        )

    @app.post("/api/explain-sentence")
    def api_explain_sentence():
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        payload = request.get_json(silent=True) or {}
        analysis_id = payload.get("analysis_id")
        sentence_index = payload.get("sentence_index")
        if not isinstance(analysis_id, int) or not isinstance(sentence_index, int):
            return jsonify({"error": "analysis_id and sentence_index are required."}), 400
        article = store.get_analysis(user, analysis_id)
        if not article:
            return jsonify({"error": "Analysis not found."}), 404
        if article.get("sensitive_terms") and not session.get("adult", False):
            return jsonify({"error": "Restricted under under-18 content settings."}), 403

        highlights = article.get("highlights") or []
        if sentence_index < 0 or sentence_index >= len(highlights):
            return jsonify({"error": "Sentence index out of range."}), 400

        target = highlights[sentence_index]
        start = max(0, sentence_index - 1)
        end = min(len(highlights), sentence_index + 2)
        context = " ".join(highlights[i]["text"] for i in range(start, end))

        ai_exp = (
            ai_adapter.explain_sentence(target["text"], context, target.get("tags", []))
            if ai_adapter.enabled
            else None
        )
        if ai_exp:
            return jsonify({"sentence": target["text"], "tags": target.get("tags", []), **ai_exp})

        local_exp = explain_sentence_local(
            target["text"],
            context,
            target.get("tags", []),
            polarity=target.get("polarity"),
            claim_cue=target.get("claim_cue", ""),
        )
        return jsonify({"sentence": target["text"], "tags": target.get("tags", []), **local_exp})

    @app.post("/api/qa")
    def api_qa():
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        payload = request.get_json(silent=True) or {}
        question = str(payload.get("question", "")).strip()
        analysis_id = payload.get("analysis_id")
        comparison_id = payload.get("comparison_id")
        adult = bool(session.get("adult", False))

        articles: list[dict[str, Any]] = []
        if isinstance(analysis_id, int):
            art = store.get_analysis(user, analysis_id)
            if not art:
                return jsonify({"error": "Article not found."}), 404
            if art.get("sensitive_terms") and not adult:
                return jsonify({"error": "Restricted under under-18 content settings."}), 403
            articles = [art]
        elif isinstance(comparison_id, int):
            comp = store.get_comparison(user, comparison_id)
            if not comp:
                return jsonify({"error": "Comparison not found."}), 404
            if comp.get("contains_sensitive") and not adult:
                return jsonify({"error": "Restricted under under-18 content settings."}), 403
            ids = [int(x) for x in (comp.get("analysis_ids") or [])]
            articles = store.get_analyses_by_ids(user, ids)
            if not adult and any(bool(a.get("sensitive_terms")) for a in articles):
                return jsonify({"error": "Restricted under under-18 content settings."}), 403
        else:
            return jsonify({"error": "Provide analysis_id or comparison_id."}), 400

        try:
            result = answer_question(question, articles, ai_adapter=ai_adapter)
            return jsonify(result)
        except ValueError as err:
            return jsonify({"error": str(err)}), 400

    @app.get("/api/dashboard")
    def api_dashboard():
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        adult = bool(session.get("adult", False))
        analyses, comparisons = _visible_data(user, adult)
        return jsonify(build_dashboard_data(analyses, comparisons))

    @app.get("/api/health")
    def api_health():
        return jsonify(
            {
                "ok": True,
                "analysis": ai_adapter.describe()["label"],
                "ai": ai_adapter.describe(),
                "publisherResearch": "configured" if cfg.brave_search_api_key else "not configured",
                "supabaseEnabled": cfg.supabase_enabled,
            }
        )

    @app.post("/demo-seed")
    def demo_seed():
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        created_ids: list[int] = []
        for sample in DEMO_SAMPLES:
            outcome = _run_and_store_analysis(
                user=maybe_user,
                input_mode="text",
                raw_url="",
                raw_text=sample["text"],
                title=sample["title"],
                source_override=sample["source_name"],
            )
            if not outcome.get("blocked"):
                created_ids.append(int(outcome["id"]))
        if request.is_json:
            return jsonify({"created_ids": created_ids, "count": len(created_ids)})
        flash(f"Loaded {len(created_ids)} fictional demo stories for side-by-side comparison.", "success")
        return redirect(url_for("home", _anchor="history"))

    @app.post("/api/analyze")
    def api_analyze():
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        payload = request.get_json(silent=True) or {}
        if payload.get("text") is not None and not isinstance(payload.get("text"), str):
            return jsonify({"error": "Article text must be plain text."}), 400
        if payload.get("url") is not None and not isinstance(payload.get("url"), str):
            return jsonify({"error": "Article URL must be text."}), 400

        raw_text = str(payload.get("text") or "").strip()
        raw_url = str(payload.get("url") or "").strip()
        title = str(payload.get("title") or "").strip()[:300]
        source_override = str(payload.get("source") or "").strip()[:120]

        if len(raw_text) > MAX_ARTICLE_CHARS:
            return jsonify({"error": f"Article text must be {MAX_ARTICLE_CHARS:,} characters or fewer."}), 413
        if not raw_text and not raw_url:
            return jsonify({"error": "Paste article text or enter an article URL."}), 400

        try:
            outcome = _run_and_store_analysis(
                user=user,
                input_mode="",
                raw_url=raw_url,
                raw_text=raw_text,
                title=title,
                source_override=source_override,
            )
        except ValueError as err:
            return jsonify({"error": str(err)}), 400
        except StorageError as err:
            return jsonify({"error": str(err)}), 500

        if outcome.get("blocked"):
            return jsonify(
                {
                    "error": (
                        "This article matched sensitive-content keywords and is hidden under under-18 protections."
                    )
                }
            ), 403

        return jsonify({"article": outcome})

    @app.get("/api/related/<int:analysis_id>")
    def api_related(analysis_id: int):
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        article = store.get_analysis(user, analysis_id)
        if not article:
            return jsonify({"error": "Analysis not found."}), 404
        adult = bool(session.get("adult", False))
        if article.get("sensitive_terms") and not adult:
            return jsonify({"error": "Restricted under under-18 content settings."}), 403
        stories = _find_related_stories(
            article["title"],
            article.get("keywords") or [],
            adult=adult,
            lang=article.get("language_code", "auto"),
        )
        return jsonify({"stories": stories})

    @app.post("/api/compare")
    def api_compare():
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        payload = request.get_json(silent=True) or {}
        raw_ids = payload.get("ids") or []
        if not isinstance(raw_ids, list) or len(raw_ids) < 2 or len(raw_ids) > 5:
            return jsonify({"error": "Select between 2 and 5 saved articles."}), 400
        try:
            ids = list(dict.fromkeys(int(x) for x in raw_ids))
        except (TypeError, ValueError):
            return jsonify({"error": "Article IDs must be integers."}), 400
        if len(ids) < 2:
            return jsonify({"error": "Select at least 2 distinct articles."}), 400

        rows = store.get_analyses_by_ids(user, ids)
        by_id = {int(row["id"]): row for row in rows}
        if len(by_id) != len(ids):
            return jsonify({"error": "One or more selected articles could not be found."}), 404
        contains_sensitive = any(bool(item.get("sensitive_terms")) for item in by_id.values())
        if contains_sensitive and not session.get("adult", False):
            return jsonify({"error": "Restricted under under-18 content settings."}), 403

        articles = [by_id[aid] for aid in ids]
        report = compare_articles(articles, ai_adapter=ai_adapter)
        title = "Coverage comparison: " + ", ".join(a["title"] for a in articles[:2])
        comp_id = store.create_comparison(user, title, ids, report, contains_sensitive)
        return jsonify({"id": comp_id, "title": title, "comparison": report})

    @app.post("/api/compare-related")
    def api_compare_related():
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        payload = request.get_json(silent=True) or {}
        raw_base_id = payload.get("base_id")
        related_url = str(payload.get("url") or "").strip()
        related_title = str(payload.get("title") or "").strip()[:300]
        related_source = str(payload.get("source_name") or "").strip()[:120]
        pasted_text = str(payload.get("text") or "").strip()

        try:
            base_id = int(raw_base_id)
        except (TypeError, ValueError):
            return jsonify({"error": "Valid base_id is required."}), 400
        if not related_url and not pasted_text:
            return jsonify({"error": "Provide a related article URL or paste article text."}), 400

        base_article = store.get_analysis(user, base_id)
        if not base_article:
            return jsonify({"error": "Base article not found."}), 404
        if base_article.get("sensitive_terms") and not session.get("adult", False):
            return jsonify({"error": "Restricted under under-18 content settings."}), 403
        if related_url and related_url == (base_article.get("source_url") or "") and not pasted_text:
            return jsonify({"error": "Choose a related story from a different article link."}), 400

        try:
            comp_id, related_article, comp_title = _compare_related_flow(
                user=user,
                base_article=base_article,
                related_url=related_url,
                related_title=related_title,
                related_source=related_source,
                pasted_text=pasted_text,
            )
            all_visible, all_comparisons = _visible_data(user, bool(session.get("adult", False)))
            status = build_article_comparison_status(base_id, all_visible, all_comparisons)
            return jsonify(
                {
                    "ok": True,
                    "comparison_id": comp_id,
                    "comparison_url": url_for("view_comparison", comparison_id=comp_id, created="1"),
                    "article_id": related_article["id"],
                    "article_title": related_article["title"],
                    "article_url": url_for("view_article", analysis_id=related_article["id"]),
                    "title": comp_title,
                    "article_comparison_status": status,
                }
            )
        except PermissionError as err:
            return jsonify({"ok": False, "blocked": True, "error": str(err)}), 403
        except ValueError as err:
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": str(err),
                        "fallback_available": True,
                        "base_id": base_id,
                        "url": related_url,
                        "title": related_title,
                        "source_name": related_source,
                    }
                ),
                422,
            )
        except StorageError as err:
            return jsonify({"ok": False, "error": str(err)}), 500

    @app.get("/api/history")
    def api_history():
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        adult = bool(session.get("adult", False))
        all_visible, all_comparisons = _visible_data(user, adult)
        for row in all_visible:
            _enrich_trust(row, all_visible)
        dashboard = build_dashboard_data(all_visible, all_comparisons)
        comparison_statuses = {
            str(a["id"]): build_article_comparison_status(int(a["id"]), all_visible, all_comparisons)
            for a in all_visible[:150]
        }
        return jsonify(
            {
                "articles": all_visible[:150],
                "comparisons": all_comparisons[:50],
                "dashboard": dashboard,
                "comparison_statuses": comparison_statuses,
                "adult": adult,
            }
        )

    @app.post("/api/favorite/<int:analysis_id>")
    def api_favorite(analysis_id: int):
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        updated = store.toggle_favorite(user, analysis_id)
        if updated is None:
            return jsonify({"error": "Analysis not found."}), 404
        return jsonify({"id": analysis_id, "favorite": updated})

    @app.delete("/api/article/<int:analysis_id>")
    def api_delete_article(analysis_id: int):
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        if not store.delete_analysis(user, analysis_id):
            return jsonify({"error": "Analysis not found."}), 404
        return jsonify({"deleted": analysis_id})

    @app.post("/api/delete-all")
    def api_delete_all():
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        store.delete_all(user)
        return jsonify({"ok": True})

    @app.post("/api/feedback")
    def api_feedback():
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        payload = request.get_json(silent=True) or {}
        analysis_id = payload.get("analysis_id")
        kind = str(payload.get("kind") or "").strip()
        note = str(payload.get("note") or "").strip()
        allowed = {
            "helpful",
            "not_helpful",
            "incorrect_summary",
            "incorrect_tone",
            "incorrect_entities",
            "incorrect_trust",
            "incorrect_comparison",
            "other",
        }
        if not isinstance(analysis_id, int) or kind not in allowed:
            return jsonify({"error": "Valid analysis_id and feedback kind are required."}), 400
        if not store.add_feedback(user, analysis_id, kind, note):
            return jsonify({"error": "Analysis not found."}), 404
        return jsonify({"ok": True})

    research_rate: dict[str, tuple[float, int]] = {}

    @app.post("/api/publisher-research")
    def api_publisher_research():
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        key = request.remote_addr or "unknown"
        now = time.monotonic()
        started, count = research_rate.get(key, (now, 0))
        if now - started >= 60.0:
            started, count = now, 0
        if count >= 12:
            return jsonify({"error": "Too many publisher research requests. Try again in a minute."}), 429
        research_rate[key] = (started, count + 1)

        payload = request.get_json(silent=True) or {}
        url_val = payload.get("url")
        analysis_id = payload.get("analysis_id")
        if not isinstance(url_val, str) or not url_val.strip():
            return jsonify({"error": "An article URL is required to identify its publisher host."}), 400
        try:
            research = research_publisher(url_val, api_key=cfg.brave_search_api_key)
        except ValueError as err:
            return jsonify({"error": str(err)}), 400
        updated_trust = None
        if isinstance(analysis_id, int):
            art = store.get_analysis(user, analysis_id)
            if art:
                all_visible, _ = _visible_data(user, bool(session.get("adult", False)))
                updated_trust = _enrich_trust(art, all_visible, publisher_research=research)["trust_assessment"]
        return jsonify({"research": research, "trust_assessment": updated_trust})

    @app.get("/export.pdf")
    def export_portfolio_pdf():
        maybe_user = require_user_or_redirect("auth")
        if not isinstance(maybe_user, CurrentUser):
            return maybe_user
        adult = bool(session.get("adult", False))
        all_visible, all_comparisons = _visible_data(maybe_user, adult)
        for row in all_visible:
            _enrich_trust(row, all_visible)
        rows = all_visible[:50]
        comps = all_comparisons[:20]
        try:
            buffer = build_portfolio_pdf_report(rows, comps)
        except ImportError:
            flash("PDF export requires reportlab. Install requirements.txt and restart the app.", "error")
            return redirect(url_for("home", _anchor="history"))
        return send_file(
            buffer,
            mimetype="application/pdf",
            as_attachment=True,
            download_name="newslens-portfolio-report.pdf",
        )

    @app.post("/api/report")
    def api_report():
        user = current_user()
        if user is None:
            return jsonify({"error": "Authentication required."}), 401
        payload = request.get_json(silent=True) or {}
        adult = bool(session.get("adult", False))
        raw_articles = payload.get("articles")
        raw_comparisons = payload.get("comparisons")
        if raw_articles is None:
            articles = store.list_analyses(user, include_sensitive=adult, limit=50)
            comparisons = store.list_comparisons(user, include_sensitive=adult, limit=20)
        else:
            if not isinstance(raw_articles, list) or len(raw_articles) > 50:
                return jsonify({"error": "The report must include between 0 and 50 saved articles."}), 400
            articles = [
                {
                    "title": str(item.get("title") or "")[:200],
                    "source_name": str(item.get("source_name") or item.get("src") or "Pasted text")[:160],
                    "created_at": str(item.get("created_at") or item.get("date") or "")[:40],
                    "source_url": str(item.get("source_url") or item.get("url") or "")[:500],
                    "tone": str(item.get("tone") or item.get("label") or "Unavailable")[:40],
                    "trust_score": int(item.get("trust_score") or 0),
                    "summary": (
                        " ".join(str(x) for x in item["summary"][:3])
                        if isinstance(item.get("summary"), list)
                        else str(item.get("summary") or "")[:3000]
                    ),
                    "key_points": [
                        str(x)[:1000] for x in (item.get("key_points") or item.get("points") or [])[:5]
                    ],
                    "research": item.get("research") if isinstance(item.get("research"), dict) else None,
                }
                for item in raw_articles
                if isinstance(item, dict)
            ]
            comparisons = raw_comparisons if isinstance(raw_comparisons, list) else []
        try:
            buffer = build_portfolio_pdf_report(articles, comparisons)
        except ImportError:
            return jsonify({"error": "PDF export requires reportlab."}), 500
        return send_file(
            buffer,
            mimetype="application/pdf",
            as_attachment=True,
            download_name="newslens-news-analysis-report.pdf",
        )

    @app.post("/api/contact")
    def api_contact():
        payload = request.get_json(silent=True) or {}
        name = str(payload.get("name") or "").strip()
        email = str(payload.get("email") or "").strip()
        message = str(payload.get("message") or "").strip()
        if (
            not name
            or len(name) > 120
            or not message
            or len(message) > 4000
            or not email
            or len(email) > 200
            or not re.match(r"^\S+@\S+\.\S+$", email)
        ):
            return jsonify({"ok": False, "error": "Invalid contact input."}), 400
        data_dir = BASE_DIR / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        entry = {
            "name": name,
            "email": email,
            "message": message,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        with (data_dir / "contact.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return jsonify({"ok": True})

    return app


app = create_app()

if __name__ == "__main__":
    cfg = app.config["NEWSLENS_CONFIG"]
    app.run(debug=cfg.debug)
