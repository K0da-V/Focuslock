"""Persistência SQLite do FocusLock (perfis, regras, sessões, eventos, configurações)."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from .models import AppRule, EventRow, Profile, SessionRow, SiteRule

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    default_minutes INTEGER NOT NULL DEFAULT 25,
    strict_default INTEGER NOT NULL DEFAULT 0,
    pause_every_minutes INTEGER NOT NULL DEFAULT 0,
    pause_length_minutes INTEGER NOT NULL DEFAULT 0,
    break_mode TEXT NOT NULL DEFAULT 'keep',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS profile_apps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    exe_path TEXT NOT NULL,
    match_type TEXT NOT NULL DEFAULT 'path',
    UNIQUE (profile_id, exe_path)
);
CREATE TABLE IF NOT EXISTS profile_sites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    pattern TEXT NOT NULL,
    include_subdomains INTEGER NOT NULL DEFAULT 1,
    UNIQUE (profile_id, pattern)
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL,
    profile_name TEXT NOT NULL,
    started_at REAL NOT NULL,
    ended_at REAL,
    planned_seconds INTEGER NOT NULL,
    focus_seconds INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    strict INTEGER NOT NULL DEFAULT 0,
    blocked_apps INTEGER NOT NULL DEFAULT 0,
    blocked_sites INTEGER NOT NULL DEFAULT 0,
    end_reason TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id);
CREATE INDEX IF NOT EXISTS idx_sessions_started ON sessions(started_at);
"""

DEFAULT_SETTINGS = {
    "autostart": "0",
    "recovery_policy": "ask",          # ask | resume | end
    "notifications": "1",
    "recovery_wait_seconds": "60",
    "recovery_code_hash": "",          # PBKDF2
    "recovery_code_salt": "",
    "last_profile_id": "",
}


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        with self._lock:
            self._conn.executescript(SCHEMA)
            for key, value in DEFAULT_SETTINGS.items():
                self._conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (key, value))
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ perfis
    def list_profiles(self) -> list[Profile]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM profiles ORDER BY name COLLATE NOCASE").fetchall()
        return [self._profile_from_row(r) for r in rows]

    def get_profile(self, profile_id: int) -> Profile | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM profiles WHERE id=?", (profile_id,)).fetchone()
        return self._profile_from_row(row) if row else None

    def create_profile(self, p: Profile) -> Profile:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO profiles(name, description, default_minutes, strict_default,"
                " pause_every_minutes, pause_length_minutes, break_mode, created_at)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (p.name, p.description, p.default_minutes, int(p.strict_default),
                 p.pause_every_minutes, p.pause_length_minutes, p.break_mode,
                 p.created_at or time.time()),
            )
            self._conn.commit()
            p.id = int(cur.lastrowid)
        return p

    def update_profile(self, p: Profile) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE profiles SET name=?, description=?, default_minutes=?, strict_default=?,"
                " pause_every_minutes=?, pause_length_minutes=?, break_mode=? WHERE id=?",
                (p.name, p.description, p.default_minutes, int(p.strict_default),
                 p.pause_every_minutes, p.pause_length_minutes, p.break_mode, p.id),
            )
            self._conn.commit()

    def delete_profile(self, profile_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM profile_apps WHERE profile_id=?", (profile_id,))
            self._conn.execute("DELETE FROM profile_sites WHERE profile_id=?", (profile_id,))
            self._conn.execute("DELETE FROM profiles WHERE id=?", (profile_id,))
            self._conn.commit()

    def duplicate_profile(self, profile_id: int, new_name: str) -> Profile | None:
        src = self.get_profile(profile_id)
        if not src:
            return None
        clone = Profile(id=None, name=new_name, description=src.description,
                        default_minutes=src.default_minutes, strict_default=src.strict_default,
                        pause_every_minutes=src.pause_every_minutes,
                        pause_length_minutes=src.pause_length_minutes,
                        break_mode=src.break_mode, created_at=time.time())
        clone = self.create_profile(clone)
        for app in src.apps:
            self.add_app(clone.id, app.name, app.exe_path, app.match_type)
        for site in src.sites:
            self.add_site(clone.id, site.pattern, site.include_subdomains)
        return self.get_profile(clone.id)

    def _profile_from_row(self, row: sqlite3.Row) -> Profile:
        profile = Profile(
            id=row["id"], name=row["name"], description=row["description"],
            default_minutes=row["default_minutes"], strict_default=bool(row["strict_default"]),
            pause_every_minutes=row["pause_every_minutes"],
            pause_length_minutes=row["pause_length_minutes"],
            break_mode=row["break_mode"], created_at=row["created_at"],
        )
        profile.apps = self.list_apps(profile.id)
        profile.sites = self.list_sites(profile.id)
        return profile

    # -------------------------------------------------------------- aplicativos
    def list_apps(self, profile_id: int) -> list[AppRule]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM profile_apps WHERE profile_id=? ORDER BY name COLLATE NOCASE",
                (profile_id,)).fetchall()
        return [AppRule(id=r["id"], profile_id=r["profile_id"], name=r["name"],
                        exe_path=r["exe_path"], match_type=r["match_type"]) for r in rows]

    def add_app(self, profile_id: int, name: str, exe_path: str, match_type: str = "path") -> AppRule:
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO profile_apps(profile_id, name, exe_path, match_type) VALUES(?,?,?,?)",
                (profile_id, name, exe_path, match_type))
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM profile_apps WHERE id=?", (cur.lastrowid,)).fetchone()
        if row is None:  # já existia (UNIQUE)
            with self._lock:
                row = self._conn.execute(
                    "SELECT * FROM profile_apps WHERE profile_id=? AND exe_path=?",
                    (profile_id, exe_path)).fetchone()
        return AppRule(id=row["id"], profile_id=row["profile_id"], name=row["name"],
                       exe_path=row["exe_path"], match_type=row["match_type"])

    def delete_app(self, app_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM profile_apps WHERE id=?", (app_id,))
            self._conn.commit()

    def app_profile_id(self, app_id: int) -> int | None:
        with self._lock:
            row = self._conn.execute("SELECT profile_id FROM profile_apps WHERE id=?", (app_id,)).fetchone()
        return int(row["profile_id"]) if row else None

    # -------------------------------------------------------------------- sites
    def list_sites(self, profile_id: int) -> list[SiteRule]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM profile_sites WHERE profile_id=? ORDER BY pattern", (profile_id,)).fetchall()
        return [SiteRule(id=r["id"], profile_id=r["profile_id"], pattern=r["pattern"],
                         include_subdomains=bool(r["include_subdomains"])) for r in rows]

    def add_site(self, profile_id: int, pattern: str, include_subdomains: bool = True) -> SiteRule:
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO profile_sites(profile_id, pattern, include_subdomains) VALUES(?,?,?)",
                (profile_id, pattern, int(include_subdomains)))
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM profile_sites WHERE profile_id=? AND pattern=?",
                (profile_id, pattern)).fetchone()
        return SiteRule(id=row["id"], profile_id=row["profile_id"], pattern=row["pattern"],
                        include_subdomains=bool(row["include_subdomains"]))

    def delete_site(self, site_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM profile_sites WHERE id=?", (site_id,))
            self._conn.commit()

    def site_profile_id(self, site_id: int) -> int | None:
        with self._lock:
            row = self._conn.execute("SELECT profile_id FROM profile_sites WHERE id=?", (site_id,)).fetchone()
        return int(row["profile_id"]) if row else None

    # ----------------------------------------------------------------- sessões
    def create_session(self, profile: Profile, planned_seconds: int, strict: bool) -> SessionRow:
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO sessions(profile_id, profile_name, started_at, planned_seconds,"
                " focus_seconds, status, strict) VALUES(?,?,?,?,0,'active',?)",
                (profile.id, profile.name, now, planned_seconds, int(strict)))
            self._conn.commit()
            sid = int(cur.lastrowid)
        return self.get_session(sid)

    def get_session(self, session_id: int) -> SessionRow | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        return self._session_from_row(row) if row else None

    def active_session(self) -> SessionRow | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE status IN ('active','break') ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return self._session_from_row(row) if row else None

    def update_session(self, s: SessionRow) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET ended_at=?, focus_seconds=?, status=?,"
                " blocked_apps=?, blocked_sites=?, end_reason=? WHERE id=?",
                (s.ended_at, s.focus_seconds, s.status, s.blocked_apps,
                 s.blocked_sites, s.end_reason, s.id))
            self._conn.commit()

    def recent_sessions(self, limit: int = 10) -> list[SessionRow]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM sessions WHERE status NOT IN ('active','break')"
                " ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._session_from_row(r) for r in rows]

    def _session_from_row(self, row: sqlite3.Row) -> SessionRow:
        return SessionRow(id=row["id"], profile_id=row["profile_id"], profile_name=row["profile_name"],
                          started_at=row["started_at"], ended_at=row["ended_at"],
                          planned_seconds=row["planned_seconds"], focus_seconds=row["focus_seconds"],
                          status=row["status"], strict=bool(row["strict"]),
                          blocked_apps=row["blocked_apps"], blocked_sites=row["blocked_sites"],
                          end_reason=row["end_reason"])

    # ----------------------------------------------------------------- eventos
    def add_event(self, session_id: int | None, kind: str, detail: str = "") -> None:
        with self._lock:
            self._conn.execute("INSERT INTO events(session_id, ts, kind, detail) VALUES(?,?,?,?)",
                               (session_id, time.time(), kind, detail))
            self._conn.commit()

    def recent_events(self, limit: int = 30) -> list[EventRow]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [EventRow(id=r["id"], session_id=r["session_id"], ts=r["ts"], kind=r["kind"],
                         detail=r["detail"]) for r in rows]

    # -------------------------------------------------------------- settings
    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value))
            self._conn.commit()

    def all_settings(self) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}

    # ------------------------------------------------------------ estatísticas
    def stats(self, now: float | None = None) -> dict:
        now = now or time.time()
        with self._lock:
            totals = self._conn.execute(
                "SELECT COUNT(*) AS total,"
                " SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS completed,"
                " SUM(CASE WHEN status='interrupted' THEN 1 ELSE 0 END) AS interrupted,"
                " COALESCE(SUM(CASE WHEN status IN ('completed','interrupted') THEN focus_seconds ELSE 0 END),0) AS focus,"
                " COALESCE(SUM(blocked_apps),0) AS blocked_apps,"
                " COALESCE(SUM(blocked_sites),0) AS blocked_sites"
                " FROM sessions").fetchone()
            top = self._conn.execute(
                "SELECT profile_name, COALESCE(SUM(focus_seconds),0) AS secs FROM sessions"
                " GROUP BY profile_name ORDER BY secs DESC LIMIT 1").fetchone()
            daily = self._conn.execute(
                "SELECT strftime('%Y-%m-%d', started_at, 'unixepoch', 'localtime') AS day,"
                " COALESCE(SUM(focus_seconds),0) AS secs"
                " FROM sessions WHERE started_at > ? GROUP BY day ORDER BY day", (now - 86400 * 14,)).fetchall()
            per_profile = self._conn.execute(
                "SELECT profile_name, COALESCE(SUM(focus_seconds),0) AS secs, COUNT(*) AS n"
                " FROM sessions GROUP BY profile_name ORDER BY secs DESC").fetchall()
        finished = int(totals["completed"] or 0) + int(totals["interrupted"] or 0)
        avg = (totals["focus"] / finished) if finished else 0
        return {
            "sessions_total": int(totals["total"] or 0),
            "sessions_completed": int(totals["completed"] or 0),
            "sessions_interrupted": int(totals["interrupted"] or 0),
            "focus_seconds": int(totals["focus"] or 0),
            "blocked_apps": int(totals["blocked_apps"] or 0),
            "blocked_sites": int(totals["blocked_sites"] or 0),
            "avg_session_seconds": round(avg),
            "top_profile": top["profile_name"] if top else None,
            "daily": [{"day": r["day"], "seconds": int(r["secs"])} for r in daily],
            "per_profile": [{"name": r["profile_name"], "seconds": int(r["secs"]), "sessions": r["n"]}
                            for r in per_profile],
        }
