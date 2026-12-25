from __future__ import annotations

import json
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

from flask import g

from .auth import CurrentUser, LOCAL_USER_ID
from .config import AppConfig


class StorageError(RuntimeError):
    """Raised when database persistence fails."""


_JSON_LIST_KEYS = ("trust_details", "key_points", "keywords", "claims", "timeline", "highlights", "sensitive_terms")
_JSON_DICT_KEYS = ("entities", "tone_evidence", "reading_complexity")


def _normalize_analysis_record(raw: dict[str, Any]) -> dict[str, Any]:
    item = dict(raw)
    for key in _JSON_LIST_KEYS:
        val = item.get(key)
        if isinstance(val, str):
            if key == "trust_details" and not val.strip().startswith("["):
                item[key] = val.splitlines()
            else:
                try:
                    parsed = json.loads(val or "[]")
                    item[key] = parsed if isinstance(parsed, list) else []
                except (TypeError, json.JSONDecodeError):
                    item[key] = []
        elif isinstance(val, list):
            item[key] = val
        else:
            item[key] = []
    for key in _JSON_DICT_KEYS:
        val = item.get(key)
        if isinstance(val, str):
            try:
                parsed = json.loads(val or "{}")
                item[key] = parsed if isinstance(parsed, dict) else {}
            except (TypeError, json.JSONDecodeError):
                item[key] = {}
        elif isinstance(val, dict):
            item[key] = val
        else:
            item[key] = {}
    item["favorite"] = bool(item.get("favorite", False))
    item["language_supported"] = bool(item.get("language_supported", True))
    item["source_name"] = item.get("source_name") or _domain_from_url(item.get("source_url", ""))
    item["created_at"] = str(item.get("created_at") or "")
    return item


def _domain_from_url(url: str | None) -> str:
    if not url:
        return "Pasted text"
    return urllib.parse.urlparse(url).hostname or "Pasted text"


class SQLiteStore:
    def __init__(self, config: AppConfig) -> None:
        self.db_path = config.db_path

    def init_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(
                """CREATE TABLE IF NOT EXISTS analyses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL DEFAULT 'local-prototype',
                    title TEXT NOT NULL,
                    source_url TEXT,
                    source_name TEXT NOT NULL DEFAULT 'Pasted text',
                    author TEXT DEFAULT '',
                    published_at TEXT DEFAULT '',
                    article_text TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    summary_method TEXT NOT NULL DEFAULT 'extractive',
                    tone TEXT NOT NULL,
                    tone_strength REAL NOT NULL,
                    tone_confidence REAL,
                    tone_method TEXT NOT NULL DEFAULT 'textblob',
                    trust_score INTEGER NOT NULL,
                    trust_details TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'Unavailable',
                    language_code TEXT NOT NULL DEFAULT 'en',
                    language_supported INTEGER NOT NULL DEFAULT 1,
                    key_points TEXT NOT NULL DEFAULT '[]',
                    keywords TEXT NOT NULL DEFAULT '[]',
                    entities TEXT NOT NULL DEFAULT '{}',
                    reading_minutes INTEGER NOT NULL DEFAULT 1,
                    reading_complexity TEXT NOT NULL DEFAULT '{}',
                    claims TEXT NOT NULL DEFAULT '[]',
                    timeline TEXT NOT NULL DEFAULT '[]',
                    highlights TEXT NOT NULL DEFAULT '[]',
                    tone_evidence TEXT NOT NULL DEFAULT '{}',
                    sensitive_terms TEXT NOT NULL DEFAULT '[]',
                    favorite INTEGER NOT NULL DEFAULT 0
                )"""
            )
            existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(analyses)")}
            additions = {
                "user_id": f"TEXT NOT NULL DEFAULT '{LOCAL_USER_ID}'",
                "source_name": "TEXT NOT NULL DEFAULT 'Pasted text'",
                "author": "TEXT DEFAULT ''",
                "published_at": "TEXT DEFAULT ''",
                "summary_method": "TEXT NOT NULL DEFAULT 'extractive'",
                "tone_confidence": "REAL",
                "tone_method": "TEXT NOT NULL DEFAULT 'textblob'",
                "language": "TEXT NOT NULL DEFAULT 'Unavailable'",
                "language_code": "TEXT NOT NULL DEFAULT 'en'",
                "language_supported": "INTEGER NOT NULL DEFAULT 1",
                "key_points": "TEXT NOT NULL DEFAULT '[]'",
                "keywords": "TEXT NOT NULL DEFAULT '[]'",
                "entities": "TEXT NOT NULL DEFAULT '{}'",
                "reading_minutes": "INTEGER NOT NULL DEFAULT 1",
                "reading_complexity": "TEXT NOT NULL DEFAULT '{}'",
                "claims": "TEXT NOT NULL DEFAULT '[]'",
                "timeline": "TEXT NOT NULL DEFAULT '[]'",
                "highlights": "TEXT NOT NULL DEFAULT '[]'",
                "tone_evidence": "TEXT NOT NULL DEFAULT '{}'",
                "sensitive_terms": "TEXT NOT NULL DEFAULT '[]'",
                "favorite": "INTEGER NOT NULL DEFAULT 0",
            }
            for col_name, col_def in additions.items():
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE analyses ADD COLUMN {col_name} {col_def}")

            conn.execute(
                """CREATE TABLE IF NOT EXISTS feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL DEFAULT 'local-prototype',
                    analysis_id INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    note TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(analysis_id) REFERENCES analyses(id) ON DELETE CASCADE
                )"""
            )
            fb_cols = {row[1] for row in conn.execute("PRAGMA table_info(feedback)")}
            if "user_id" not in fb_cols:
                conn.execute(f"ALTER TABLE feedback ADD COLUMN user_id TEXT NOT NULL DEFAULT '{LOCAL_USER_ID}'")

            conn.execute(
                """CREATE TABLE IF NOT EXISTS comparisons (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL DEFAULT 'local-prototype',
                    title TEXT NOT NULL,
                    analysis_ids TEXT NOT NULL,
                    report TEXT NOT NULL,
                    contains_sensitive INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )"""
            )
            comp_cols = {row[1] for row in conn.execute("PRAGMA table_info(comparisons)")}
            if "user_id" not in comp_cols:
                conn.execute(f"ALTER TABLE comparisons ADD COLUMN user_id TEXT NOT NULL DEFAULT '{LOCAL_USER_ID}'")
            if "contains_sensitive" not in comp_cols:
                conn.execute("ALTER TABLE comparisons ADD COLUMN contains_sensitive INTEGER NOT NULL DEFAULT 0")
        finally:
            conn.close()

    def _conn(self) -> sqlite3.Connection:
        if "sqlite_conn" not in g:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            g.sqlite_conn = conn
        return g.sqlite_conn

    def close(self) -> None:
        conn = g.pop("sqlite_conn", None)
        if conn is not None:
            conn.close()

    def create_analysis(self, user: CurrentUser, record: dict[str, Any]) -> int:
        created = datetime.now(timezone.utc).isoformat(timespec="minutes")
        conn = self._conn()
        cursor = conn.execute(
            """INSERT INTO analyses (
                user_id, title, source_url, source_name, author, published_at,
                article_text, summary, summary_method, tone, tone_strength,
                tone_confidence, tone_method, trust_score, trust_details,
                created_at, language, language_code, language_supported,
                key_points, keywords, entities, reading_minutes,
                reading_complexity, claims, timeline, highlights,
                tone_evidence, sensitive_terms, favorite
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)""",
            (
                user.user_id,
                record["title"],
                record.get("source_url", ""),
                record.get("source_name", "Pasted text"),
                record.get("author", ""),
                record.get("published_at", ""),
                record["article_text"],
                record["summary"],
                record.get("summary_method", "extractive"),
                record["tone"],
                record["tone_strength"],
                record.get("tone_confidence"),
                record.get("tone_method", "textblob"),
                record["trust_score"],
                json.dumps(record.get("trust_details", [])),
                created,
                record["language"],
                record.get("language_code", "unknown"),
                1 if record.get("language_supported", True) else 0,
                json.dumps(record.get("key_points", [])),
                json.dumps(record.get("keywords", [])),
                json.dumps(record.get("entities", {})),
                record.get("reading_minutes", 1),
                json.dumps(record.get("reading_complexity", {})),
                json.dumps(record.get("claims", [])),
                json.dumps(record.get("timeline", [])),
                json.dumps(record.get("highlights", [])),
                json.dumps(record.get("tone_evidence", {})),
                json.dumps(record.get("sensitive_terms", [])),
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)

    def get_analysis(self, user: CurrentUser, analysis_id: int) -> dict[str, Any] | None:
        row = self._conn().execute(
            "SELECT * FROM analyses WHERE id=? AND user_id=?",
            (analysis_id, user.user_id),
        ).fetchone()
        return _normalize_analysis_record(dict(row)) if row else None

    def get_analyses_by_ids(self, user: CurrentUser, ids: list[int]) -> list[dict[str, Any]]:
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        rows = self._conn().execute(
            f"SELECT * FROM analyses WHERE user_id=? AND id IN ({placeholders})",
            [user.user_id, *ids],
        ).fetchall()
        return [_normalize_analysis_record(dict(r)) for r in rows]

    def list_analyses(
        self,
        user: CurrentUser,
        search: str = "",
        tone: str = "",
        favorite_only: bool = False,
        include_sensitive: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM analyses WHERE user_id=?"
        params: list[Any] = [user.user_id]
        if search:
            query += " AND (title LIKE ? OR summary LIKE ? OR source_url LIKE ? OR source_name LIKE ?)"
            params.extend([f"%{search}%"] * 4)
        if tone in {"Neutral", "Supportive", "Critical", "Unavailable"}:
            query += " AND tone=?"
            params.append(tone)
        if favorite_only:
            query += " AND favorite=1"
        if not include_sensitive:
            query += " AND (sensitive_terms='[]' OR sensitive_terms IS NULL)"
        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = self._conn().execute(query, params).fetchall()
        return [_normalize_analysis_record(dict(r)) for r in rows]

    def toggle_favorite(self, user: CurrentUser, analysis_id: int) -> bool | None:
        row = self._conn().execute(
            "SELECT favorite FROM analyses WHERE id=? AND user_id=?",
            (analysis_id, user.user_id),
        ).fetchone()
        if not row:
            return None
        new_val = 0 if row["favorite"] else 1
        self._conn().execute(
            "UPDATE analyses SET favorite=? WHERE id=? AND user_id=?",
            (new_val, analysis_id, user.user_id),
        )
        self._conn().commit()
        return bool(new_val)

    def delete_analysis(self, user: CurrentUser, analysis_id: int) -> bool:
        conn = self._conn()
        cur = conn.execute(
            "DELETE FROM analyses WHERE id=? AND user_id=?",
            (analysis_id, user.user_id),
        )
        if cur.rowcount == 0:
            return False
        conn.execute("DELETE FROM feedback WHERE analysis_id=? AND user_id=?", (analysis_id, user.user_id))
        for comp in conn.execute(
            "SELECT id, analysis_ids FROM comparisons WHERE user_id=?", (user.user_id,)
        ).fetchall():
            try:
                if analysis_id in json.loads(comp["analysis_ids"]):
                    conn.execute("DELETE FROM comparisons WHERE id=? AND user_id=?", (comp["id"], user.user_id))
            except (TypeError, json.JSONDecodeError):
                continue
        conn.commit()
        return True

    def delete_all(self, user: CurrentUser) -> None:
        conn = self._conn()
        conn.execute("DELETE FROM feedback WHERE user_id=?", (user.user_id,))
        conn.execute("DELETE FROM analyses WHERE user_id=?", (user.user_id,))
        conn.execute("DELETE FROM comparisons WHERE user_id=?", (user.user_id,))
        conn.commit()

    def create_comparison(
        self,
        user: CurrentUser,
        title: str,
        analysis_ids: list[int],
        report: dict[str, Any],
        contains_sensitive: bool,
    ) -> int:
        created = datetime.now(timezone.utc).isoformat(timespec="minutes")
        conn = self._conn()
        cur = conn.execute(
            """INSERT INTO comparisons (user_id, title, analysis_ids, report, contains_sensitive, created_at)
               VALUES (?,?,?,?,?,?)""",
            (user.user_id, title[:300], json.dumps(analysis_ids), json.dumps(report), 1 if contains_sensitive else 0, created),
        )
        conn.commit()
        return int(cur.lastrowid)

    def get_comparison(self, user: CurrentUser, comparison_id: int) -> dict[str, Any] | None:
        row = self._conn().execute(
            "SELECT * FROM comparisons WHERE id=? AND user_id=?",
            (comparison_id, user.user_id),
        ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["analysis_ids"] = json.loads(item.get("analysis_ids") or "[]")
        item["report"] = json.loads(item.get("report") or "{}")
        item["contains_sensitive"] = bool(item.get("contains_sensitive", False))
        return item

    def list_comparisons(
        self, user: CurrentUser, include_sensitive: bool = False, limit: int = 12
    ) -> list[dict[str, Any]]:
        query = "SELECT id, title, analysis_ids, contains_sensitive, created_at FROM comparisons WHERE user_id=?"
        params: list[Any] = [user.user_id]
        if not include_sensitive:
            query += " AND contains_sensitive=0"
        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = self._conn().execute(query, params).fetchall()
        results = []
        for r in rows:
            item = dict(r)
            item["analysis_ids"] = json.loads(item.get("analysis_ids") or "[]")
            item["contains_sensitive"] = bool(item.get("contains_sensitive", False))
            results.append(item)
        return results

    def add_feedback(self, user: CurrentUser, analysis_id: int, kind: str, note: str) -> bool:
        exists = self._conn().execute(
            "SELECT id FROM analyses WHERE id=? AND user_id=?",
            (analysis_id, user.user_id),
        ).fetchone()
        if not exists:
            return False
        created = datetime.now(timezone.utc).isoformat(timespec="minutes")
        self._conn().execute(
            "INSERT INTO feedback (user_id, analysis_id, kind, note, created_at) VALUES (?,?,?,?,?)",
            (user.user_id, analysis_id, kind, note[:500], created),
        )
        self._conn().commit()
        return True


class SupabaseStore:
    """Supabase PostgREST persistence executing under the user's JWT so RLS enforces row ownership."""

    def __init__(self, config: AppConfig) -> None:
        self.base_url = f"{config.supabase_url}/rest/v1"
        self.anon_key = config.supabase_anon_key

    def init_db(self) -> None:
        pass

    def close(self) -> None:
        pass

    def _request(
        self,
        user: CurrentUser,
        path: str,
        method: str = "GET",
        payload: Any = None,
        prefer: str = "return=representation",
    ) -> Any:
        url = f"{self.base_url}{path}"
        headers = {
            "apikey": self.anon_key,
            "Authorization": f"Bearer {user.access_token}",
            "Content-Type": "application/json",
            "Prefer": prefer,
        }
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else []
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            raise StorageError(f"Supabase database error ({err.code}): {raw[:240]}") from err
        except Exception as err:
            raise StorageError("Unable to reach Supabase database.") from err

    def create_analysis(self, user: CurrentUser, record: dict[str, Any]) -> int:
        payload = {
            "user_id": user.user_id,
            "title": record["title"],
            "source_url": record.get("source_url", ""),
            "source_name": record.get("source_name", "Pasted text"),
            "author": record.get("author", ""),
            "published_at": record.get("published_at", ""),
            "article_text": record["article_text"],
            "summary": record["summary"],
            "summary_method": record.get("summary_method", "extractive"),
            "tone": record["tone"],
            "tone_strength": record["tone_strength"],
            "tone_confidence": record.get("tone_confidence"),
            "tone_method": record.get("tone_method", "textblob"),
            "trust_score": record["trust_score"],
            "trust_details": record.get("trust_details", []),
            "language": record["language"],
            "language_code": record.get("language_code", "unknown"),
            "language_supported": bool(record.get("language_supported", True)),
            "reading_minutes": record.get("reading_minutes", 1),
            "reading_complexity": record.get("reading_complexity", {}),
            "key_points": record.get("key_points", []),
            "keywords": record.get("keywords", []),
            "entities": record.get("entities", {}),
            "claims": record.get("claims", []),
            "timeline": record.get("timeline", []),
            "highlights": record.get("highlights", []),
            "tone_evidence": record.get("tone_evidence", {}),
            "sensitive_terms": record.get("sensitive_terms", []),
            "favorite": False,
        }
        rows = self._request(user, "/analyses", method="POST", payload=payload)
        return int(rows[0]["id"])

    def get_analysis(self, user: CurrentUser, analysis_id: int) -> dict[str, Any] | None:
        rows = self._request(user, f"/analyses?id=eq.{int(analysis_id)}&select=*&limit=1")
        return _normalize_analysis_record(rows[0]) if rows else None

    def get_analyses_by_ids(self, user: CurrentUser, ids: list[int]) -> list[dict[str, Any]]:
        if not ids:
            return []
        joined = ",".join(str(int(i)) for i in ids)
        rows = self._request(user, f"/analyses?id=in.({joined})&select=*")
        return [_normalize_analysis_record(r) for r in rows]

    def list_analyses(
        self,
        user: CurrentUser,
        search: str = "",
        tone: str = "",
        favorite_only: bool = False,
        include_sensitive: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        params = ["select=*", "order=id.desc", f"limit={int(limit)}"]
        if tone in {"Neutral", "Supportive", "Critical", "Unavailable"}:
            params.append(f"tone=eq.{urllib.parse.quote(tone)}")
        if favorite_only:
            params.append("favorite=eq.true")
        if not include_sensitive:
            params.append("sensitive_terms=eq.[]")
        if search:
            term = search.replace(",", " ").replace("(", " ").replace(")", " ").strip()
            if term:
                encoded = urllib.parse.quote(f"*{term}*")
                params.append(
                    f"or=(title.ilike.{encoded},summary.ilike.{encoded},source_url.ilike.{encoded},source_name.ilike.{encoded})"
                )
        rows = self._request(user, "/analyses?" + "&".join(params))
        return [_normalize_analysis_record(r) for r in rows]

    def toggle_favorite(self, user: CurrentUser, analysis_id: int) -> bool | None:
        existing = self.get_analysis(user, analysis_id)
        if not existing:
            return None
        new_val = not existing["favorite"]
        self._request(
            user,
            f"/analyses?id=eq.{int(analysis_id)}",
            method="PATCH",
            payload={"favorite": new_val},
        )
        return new_val

    def delete_analysis(self, user: CurrentUser, analysis_id: int) -> bool:
        deleted = self._request(
            user,
            f"/analyses?id=eq.{int(analysis_id)}",
            method="DELETE",
        )
        if not deleted:
            return False
        comps = self._request(user, "/comparisons?select=id,analysis_ids")
        for comp in comps:
            if int(analysis_id) in (comp.get("analysis_ids") or []):
                self._request(user, f"/comparisons?id=eq.{int(comp['id'])}", method="DELETE")
        return True

    def delete_all(self, user: CurrentUser) -> None:
        self._request(user, f"/feedback?user_id=eq.{urllib.parse.quote(user.user_id)}", method="DELETE", prefer="return=minimal")
        self._request(user, f"/comparisons?user_id=eq.{urllib.parse.quote(user.user_id)}", method="DELETE", prefer="return=minimal")
        self._request(user, f"/analyses?user_id=eq.{urllib.parse.quote(user.user_id)}", method="DELETE", prefer="return=minimal")

    def create_comparison(
        self,
        user: CurrentUser,
        title: str,
        analysis_ids: list[int],
        report: dict[str, Any],
        contains_sensitive: bool,
    ) -> int:
        rows = self._request(
            user,
            "/comparisons",
            method="POST",
            payload={
                "user_id": user.user_id,
                "title": title[:300],
                "analysis_ids": analysis_ids,
                "report": report,
                "contains_sensitive": contains_sensitive,
            },
        )
        return int(rows[0]["id"])

    def get_comparison(self, user: CurrentUser, comparison_id: int) -> dict[str, Any] | None:
        rows = self._request(user, f"/comparisons?id=eq.{int(comparison_id)}&select=*&limit=1")
        if not rows:
            return None
        row = rows[0]
        row["contains_sensitive"] = bool(row.get("contains_sensitive", False))
        return row

    def list_comparisons(
        self, user: CurrentUser, include_sensitive: bool = False, limit: int = 12
    ) -> list[dict[str, Any]]:
        params = ["select=id,title,analysis_ids,contains_sensitive,created_at", "order=id.desc", f"limit={int(limit)}"]
        if not include_sensitive:
            params.append("contains_sensitive=eq.false")
        rows = self._request(user, "/comparisons?" + "&".join(params))
        for r in rows:
            r["contains_sensitive"] = bool(r.get("contains_sensitive", False))
        return rows

    def add_feedback(self, user: CurrentUser, analysis_id: int, kind: str, note: str) -> bool:
        if not self.get_analysis(user, analysis_id):
            return False
        self._request(
            user,
            "/feedback",
            method="POST",
            payload={
                "user_id": user.user_id,
                "analysis_id": int(analysis_id),
                "kind": kind,
                "note": note[:500],
            },
        )
        return True


def get_store(config: AppConfig) -> SQLiteStore | SupabaseStore:
    if config.supabase_enabled:
        return SupabaseStore(config)
    return SQLiteStore(config)
