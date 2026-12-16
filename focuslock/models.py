"""Dataclasses de domínio do FocusLock."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

SessionStatus = Literal["active", "break", "completed", "interrupted", "recovered"]


@dataclass
class AppRule:
    id: int | None
    profile_id: int
    name: str
    exe_path: str
    match_type: str = "path"  # 'path' (caminho completo) | 'name' (só nome do processo)
    created_at: float = 0.0


@dataclass
class SiteRule:
    id: int | None
    profile_id: int
    pattern: str
    include_subdomains: bool = True


@dataclass
class Profile:
    id: int | None
    name: str
    description: str = ""
    default_minutes: int = 25
    strict_default: bool = False
    pause_every_minutes: int = 0   # 0 = sem pausas programadas
    pause_length_minutes: int = 0
    break_mode: str = "keep"       # 'keep' = mantém allowlist | 'free' = libera tudo
    created_at: float = 0.0
    apps: list[AppRule] = field(default_factory=list)
    sites: list[SiteRule] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "description": self.description,
            "default_minutes": self.default_minutes, "strict_default": self.strict_default,
            "pause_every_minutes": self.pause_every_minutes,
            "pause_length_minutes": self.pause_length_minutes,
            "break_mode": self.break_mode,
            "apps": [{"id": a.id, "name": a.name, "exe_path": a.exe_path, "match_type": a.match_type}
                     for a in self.apps],
            "sites": [{"id": s.id, "pattern": s.pattern, "include_subdomains": s.include_subdomains}
                      for s in self.sites],
        }


@dataclass
class SessionRow:
    id: int
    profile_id: int
    profile_name: str
    started_at: float
    ended_at: float | None
    planned_seconds: int
    focus_seconds: int
    status: str
    strict: bool
    blocked_apps: int
    blocked_sites: int
    end_reason: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id, "profile_id": self.profile_id, "profile_name": self.profile_name,
            "started_at": self.started_at, "ended_at": self.ended_at,
            "planned_seconds": self.planned_seconds, "focus_seconds": self.focus_seconds,
            "status": self.status, "strict": self.strict,
            "blocked_apps": self.blocked_apps, "blocked_sites": self.blocked_sites,
            "end_reason": self.end_reason,
        }


@dataclass
class EventRow:
    id: int
    session_id: int | None
    ts: float
    kind: str
    detail: str
