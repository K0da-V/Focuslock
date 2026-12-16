"""Gerenciamento de sessões: timer, ciclos de pausa, bloqueio e recuperação
(FR-005, FR-008, FR-009, FR-010, FR-011)."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field

from . import config
from .db import Database
from .models import Profile
from .notifications import Notifier
from .process_guard import ProcessGuard
from .state import AppState, InvalidTransition, StateMachine

MIN_MINUTES, MAX_MINUTES = 1, 480


class SessionError(RuntimeError):
    """Erro de negócio (validação, estado inválido, modo rigoroso)."""


@dataclass
class Runtime:
    session_id: int
    profile_id: int
    profile_name: str
    started_at: float
    planned_seconds: int
    focus_seconds: float = 0.0
    phase: str = "focus"               # focus | break
    phase_elapsed: float = 0.0
    strict: bool = False
    blocked_apps: int = 0
    blocked_sites: int = 0
    apps: list[dict] = field(default_factory=list)
    sites: list[dict] = field(default_factory=list)
    break_mode: str = "keep"
    pause_every: int = 0
    pause_length: int = 0
    milestones: set[int] = field(default_factory=set)
    closed_apps: list[dict] = field(default_factory=list)  # {'name','exe_path'} reabertos no fim

    def to_json(self) -> dict:
        data = self.__dict__.copy()
        data["milestones"] = sorted(self.milestones)
        return data

    @classmethod
    def from_json(cls, data: dict) -> "Runtime":
        data = dict(data)
        data["milestones"] = set(data.get("milestones", []))
        return cls(**data)

    @property
    def remaining(self) -> int:
        return max(0, int(round(self.planned_seconds - self.focus_seconds)))

    def ends_at(self) -> float:
        breaks = 0
        if self.pause_every > 0 and self.pause_length > 0:
            cycles = self.planned_seconds // (self.pause_every * 60)
            breaks = cycles * self.pause_length * 60
        return self.started_at + self.planned_seconds + breaks


# --------------------------------------------------------------- código de recuperação
def hash_code(code: str) -> tuple[str, str]:
    salt = os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", code.encode("utf-8"), bytes.fromhex(salt), 120_000)
    return digest.hex(), salt


def verify_code(code: str, digest_hex: str, salt: str) -> bool:
    if not digest_hex or not salt:
        return False
    expected = bytes.fromhex(digest_hex)
    got = hashlib.pbkdf2_hmac("sha256", code.encode("utf-8"), bytes.fromhex(salt), 120_000)
    return hmac.compare_digest(expected, got)


class SessionManager:
    def __init__(self, db: Database, guard: ProcessGuard, notifier: Notifier):
        self.db = db
        self.guard = guard
        self.notifier = notifier
        self.fsm = StateMachine(AppState.IDLE)
        self._lock = threading.RLock()
        self.current: Runtime | None = None
        self.last_result: dict | None = None
        self.extension_last_seen: float = 0.0
        self.extension_version: str = ""
        self.extension_error_logged = False
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._last_tick = time.monotonic()
        self.recovery_pending: Runtime | None = None
        self.emergency_pending_until: float = 0.0
        self._last_persist = 0.0

    # ------------------------------------------------------------------ helpers
    def _notify(self, kind: str, title: str, body: str, session_id: int | None = None) -> None:
        self.db.add_event(session_id if session_id is not None else (self.current.session_id if self.current else None),
                          kind, body)
        if self.db.get_setting("notifications", "1") == "1":
            threading.Thread(target=self.notifier.toast, args=(title, body), daemon=True).start()

    def _persist(self) -> None:
        rt = self.current
        if rt is None:
            self.db.set_setting("active_runtime", "")
            return
        self.db.set_setting("active_runtime", json.dumps(rt.to_json()))
        self._last_persist = time.monotonic()

    def _runtime_apps(self, profile: Profile) -> tuple[list[dict], list[dict]]:
        apps = [{"name": a.name, "exe_path": a.exe_path, "match_type": a.match_type} for a in profile.apps]
        sites = [{"pattern": s.pattern, "include_subdomains": s.include_subdomains} for s in profile.sites]
        return apps, sites

    # ------------------------------------------------------------------- consulta
    def is_active(self) -> bool:
        return self.current is not None

    def is_strict(self) -> bool:
        return bool(self.current and self.current.strict) or self.fsm.state == AppState.RECOVERY and \
            bool(self.recovery_pending and self.recovery_pending.strict)

    def can_edit(self) -> bool:
        """Modo rigoroso bloqueia edições durante a sessão (FR-008)."""
        return not self.is_strict() or self.fsm.state in (AppState.IDLE, AppState.CONFIGURING)

    def protection_status(self) -> dict:
        rt = self.current
        connected = (time.time() - self.extension_last_seen) < 6.0
        requires_browser = bool(rt)
        browser = "not_required"
        if requires_browser:
            browser = "active" if connected else "disconnected"
        expected = config.extension_version()
        outdated = connected and expected and self.extension_version != expected
        return {
            "apps": "active" if (rt and self.guard.enabled and not self.guard.dry_run) else
                    ("simulated" if rt and self.guard.dry_run else "inactive"),
            "browser": browser,
            "extension_connected": connected,
            "extension_required": requires_browser,
            "extension_version": self.extension_version,
            "extension_expected": expected,
            "extension_outdated": bool(outdated),
            "guard_dry_run": self.guard.dry_run,
        }

    def state_payload(self) -> dict:
        rt = self.current or self.recovery_pending
        payload: dict = {"state": self.fsm.state.value, "protection": self.protection_status(),
                         "last_result": self.last_result,
                         "emergency": {"pending_until": self.emergency_pending_until}}
        if rt:
            payload["session"] = {
                "id": rt.session_id, "profile_id": rt.profile_id, "profile_name": rt.profile_name,
                "started_at": rt.started_at, "planned_seconds": rt.planned_seconds,
                "focus_seconds": int(rt.focus_seconds), "remaining": rt.remaining,
                "ends_at": rt.ends_at(), "phase": rt.phase,
                "phase_remaining": max(0, int(rt.pause_length * 60 - rt.phase_elapsed)) if rt.phase == "break" else None,
                "strict": rt.strict, "blocked_apps": rt.blocked_apps, "blocked_sites": rt.blocked_sites,
                "apps": rt.apps, "sites": rt.sites, "break_mode": rt.break_mode,
                "pause_every": rt.pause_every, "pause_length": rt.pause_length,
                "closed_apps": rt.closed_apps,
            }
        return payload

    # --------------------------------------------------------------- pré-checagem
    def preflight(self, profile_id: int) -> dict:
        profile = self.db.get_profile(profile_id)
        if not profile:
            raise SessionError("Perfil inexistente")
        apps, sites = self._runtime_apps(profile)
        self.guard.set_allowlist(apps)
        return {"open_apps": self.guard.preflight(), "apps": len(apps), "sites": len(sites)}

    # ---------------------------------------------------------------- iniciar
    def start(self, profile_id: int, minutes: int, strict: bool, close_existing: bool = False) -> Runtime:
        with self._lock:
            if self.fsm.state not in (AppState.IDLE, AppState.COMPLETED, AppState.INTERRUPTED):
                raise SessionError(f"Sessão não pode iniciar no estado {self.fsm.state.value}")
            profile = self.db.get_profile(profile_id)
            if not profile:
                raise SessionError("Perfil inexistente")
            if not (MIN_MINUTES <= int(minutes) <= MAX_MINUTES):
                raise SessionError(f"Duração deve estar entre {MIN_MINUTES} e {MAX_MINUTES} minutos")
            if not profile.apps:
                raise SessionError("O perfil não possui aplicativos autorizados: nada ficaria acessível")
            apps, sites = self._runtime_apps(profile)
            row = self.db.create_session(profile, int(minutes) * 60, strict)
            rt = Runtime(
                session_id=row.id, profile_id=profile.id, profile_name=profile.name,
                started_at=row.started_at, planned_seconds=int(minutes) * 60, strict=bool(strict),
                apps=apps, sites=sites, break_mode=profile.break_mode,
                pause_every=profile.pause_every_minutes, pause_length=profile.pause_length_minutes,
            )
            self.current = rt
            self.guard.set_allowlist(apps)
            # close_existing=True: o usuário confirmou encerrar o que já estava aberto.
            # Esses apps são registrados e reabertos quando a sessão terminar.
            # Caso contrário só processos abertos DURANTE a sessão são bloqueados (evita perda de dados).
            if close_existing:
                self._close_existing_apps(rt)
            self.guard.set_scope(None if close_existing else time.time())
            self.guard.set_enabled(True)
            if self.fsm.state in (AppState.COMPLETED, AppState.INTERRUPTED):
                self.fsm.transition(AppState.IDLE)
            if self.fsm.state is AppState.IDLE:
                self.fsm.transition(AppState.CONFIGURING)
                self.fsm.transition(AppState.READY)
            self.fsm.transition(AppState.ACTIVE_SESSION)
            self.db.set_setting("last_profile_id", str(profile.id))
            self._persist()
            self._last_tick = time.monotonic()
            self._start_thread()
            self._notify("session_start", "FocusLock — sessão iniciada",
                         f"{profile.name}: {minutes} min. Bloqueio ativo.", rt.session_id)
            return rt

    def _start_thread(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="focuslock-timer", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            now = time.monotonic()
            dt = now - self._last_tick
            self._last_tick = now
            try:
                self.advance(dt)
                self.check_extension_health()
            except Exception as exc:  # nunca derrubar o loop silenciosamente
                self._enter_error(str(exc))
            self._stop.wait(1.0)

    # ----------------------------------------------------------- avanço do tempo
    def advance(self, dt: float) -> None:
        """Avança o relógio da sessão (unidade testável: segundos de tempo real)."""
        with self._lock:
            rt = self.current
            if rt is None:
                return
            dt = max(0.0, float(dt))
            rt.phase_elapsed += dt
            if rt.phase == "focus":
                rt.focus_seconds += dt
                self._check_milestones(rt)
                if rt.focus_seconds >= rt.planned_seconds:
                    self._finish("completed", "Tempo concluído")
                    return
                if rt.pause_every > 0 and rt.pause_length > 0 and \
                        rt.phase_elapsed >= rt.pause_every * 60:
                    self._enter_break(rt)
            else:
                if rt.phase_elapsed >= rt.pause_length * 60:
                    self._end_break(rt)
            # aplicação da allowlist de processos
            if self.guard.enabled:
                blocked = self.guard.scan()
                if blocked:
                    rt.blocked_apps += len(blocked)
                    for item in blocked:
                        self.db.add_event(rt.session_id, "app_blocked",
                                          f"{item['name']} ({item['exe_path']})")
                    self._notify_blocked_batch(rt, blocked)
            if time.monotonic() - self._last_persist > 15:
                self._persist()

    def _notify_blocked_batch(self, rt: Runtime, blocked: list[dict]) -> None:
        """Uma notificação por varredura (evita enxurrada de toasts)."""
        names = sorted({b["name"] for b in blocked})
        resumo = ", ".join(names[:4]) + ("…" if len(names) > 4 else "")
        if self.guard.dry_run:
            self.db.add_event(rt.session_id, "app_blocked_simulated",
                              f"{len(blocked)} processos (modo simulação)")
            return
        self._notify("app_blocked", "FocusLock — aplicativo bloqueado",
                     f"{len(blocked)} processo(s) encerrado(s): {resumo}")

    def _check_milestones(self, rt: Runtime) -> None:
        remaining = rt.remaining
        for mark in (600, 300):
            if remaining <= mark and mark not in rt.milestones and rt.planned_seconds > mark:
                rt.milestones.add(mark)
                self._notify("milestone", "FocusLock — tempo restante",
                             f"Restam {mark // 60} minutos de concentração.", rt.session_id)

    def _enter_break(self, rt: Runtime) -> None:
        rt.phase, rt.phase_elapsed = "break", 0.0
        try:
            self.fsm.transition(AppState.BREAK)
        except InvalidTransition:
            pass
        if rt.break_mode == "free":
            self.guard.set_enabled(False)
        self._notify("break_start", "FocusLock — pausa",
                     f"Pausa de {rt.pause_length} minutos iniciada.", rt.session_id)
        self._persist()

    def _end_break(self, rt: Runtime) -> None:
        rt.phase, rt.phase_elapsed = "focus", 0.0
        try:
            self.fsm.transition(AppState.ACTIVE_SESSION)
        except InvalidTransition:
            pass
        self.guard.set_allowlist(rt.apps)
        self.guard.set_enabled(True)
        self._notify("break_end", "FocusLock — retomando",
                     "Pausa encerrada. Bloqueio reativado.", rt.session_id)
        self._persist()

    def _close_existing_apps(self, rt: Runtime) -> None:
        """Fecha os apps abertos fora da allowlist e guarda a lista para reabrir."""
        closed = self.guard.close_existing()
        if self.guard.dry_run or not closed:
            return
        seen: set[str] = set()
        for item in closed:
            path = (item.get("exe_path") or "").strip()
            if not path or path.casefold() in seen:
                continue
            seen.add(path.casefold())
            rt.closed_apps.append({"name": item.get("name") or "", "exe_path": path})
        if rt.closed_apps:
            self.db.add_event(rt.session_id, "apps_closed_for_session",
                              f"{len(rt.closed_apps)} apps fechados e serão reabertos no fim da sessão")

    def _reopen_closed_apps(self, rt: Runtime) -> None:
        """Reabre os apps que o FocusLock fechou ao iniciar a sessão."""
        apps, rt.closed_apps = rt.closed_apps, []
        if not apps:
            return
        reopened = 0
        for app in apps:
            path = (app.get("exe_path") or "").strip()
            if not path or not os.path.isfile(path):
                continue
            try:
                os.startfile(path)  # igual a um duplo clique no Windows
                reopened += 1
            except OSError:
                try:
                    subprocess.Popen([path], close_fds=True)
                    reopened += 1
                except OSError:
                    continue
        if reopened:
            self.db.add_event(rt.session_id, "apps_reopened",
                              f"{reopened} apps reabertos após a sessão")

    # ------------------------------------------------------------------- finalizar
    def _finish(self, status: str, reason: str) -> None:
        rt = self.current
        if rt is None:
            return
        self.guard.set_enabled(False)
        self._reopen_closed_apps(rt)
        row = self.db.get_session(rt.session_id)
        if row:
            row.ended_at = time.time()
            row.focus_seconds = int(rt.focus_seconds)
            row.status = status
            row.blocked_apps = rt.blocked_apps
            row.blocked_sites = rt.blocked_sites
            row.end_reason = reason
            self.db.update_session(row)
        self.current = None
        self._persist()
        target = AppState.COMPLETED if status == "completed" else AppState.INTERRUPTED
        try:
            self.fsm.transition(target)
        except InvalidTransition:
            pass
        self.last_result = {
            "status": status, "reason": reason, "profile_name": rt.profile_name,
            "focus_seconds": int(rt.focus_seconds), "blocked_apps": rt.blocked_apps,
            "blocked_sites": rt.blocked_sites, "at": time.time(),
        }
        if status == "completed":
            self._notify("session_completed", "SESSÃO CONCLUÍDA!",
                         f"{rt.profile_name}: {rt.focus_seconds // 60} min de concentração. "
                         f"{rt.blocked_apps + rt.blocked_sites} tentativas bloqueadas.", rt.session_id)
        else:
            self._notify("session_interrupted", "Sessão interrompida",
                         f"{rt.profile_name}: {reason}.", rt.session_id)
        try:
            self.fsm.transition(AppState.IDLE)
        except InvalidTransition:
            pass

    def stop(self, reason: str = "Encerrada pelo usuário") -> None:
        with self._lock:
            if not self.current:
                raise SessionError("Nenhuma sessão ativa")
            if self.current.strict:
                raise SessionError("Modo rigoroso: use a recuperação de emergência")
            self._finish("interrupted", reason)

    def _enter_error(self, detail: str) -> None:
        self.guard.set_enabled(False)
        try:
            if self.fsm.state in (AppState.ACTIVE_SESSION, AppState.BREAK):
                self.fsm.transition(AppState.ERROR)
        except InvalidTransition:
            pass
        self._notify("protection_error", "Falha na proteção", detail[:200])

    # ------------------------------------------------------------------ recuperação
    def restore(self) -> str:
        """Recupera o estado após reinício/fechamento inesperado (FR-010)."""
        raw = self.db.get_setting("active_runtime", "")
        if not raw:
            return "idle"
        try:
            rt = Runtime.from_json(json.loads(raw))
        except (ValueError, TypeError):
            self.db.set_setting("active_runtime", "")
            return "idle"
        row = self.db.get_session(rt.session_id)
        if not row:
            self.db.set_setting("active_runtime", "")
            return "idle"
        if time.time() >= rt.ends_at() or rt.focus_seconds >= rt.planned_seconds:
            row.ended_at = time.time()
            row.focus_seconds = min(int(rt.focus_seconds), rt.planned_seconds)
            row.status = "completed"
            row.end_reason = "Concluída durante recuperação"
            row.blocked_apps, row.blocked_sites = rt.blocked_apps, rt.blocked_sites
            self.db.update_session(row)
            self.db.set_setting("active_runtime", "")
            self._reopen_closed_apps(rt)
            return "expired"
        policy = self.db.get_setting("recovery_policy", "ask")
        if policy == "end":
            row.ended_at = time.time()
            row.status = "interrupted"
            row.end_reason = "Recuperação: política de encerramento"
            self.db.update_session(row)
            self.db.set_setting("active_runtime", "")
            self._reopen_closed_apps(rt)
            return "ended"
        self.recovery_pending = rt
        try:
            self.fsm.transition(AppState.RECOVERY)
        except InvalidTransition:
            pass
        if policy == "resume":
            self.resume_recovery()
            return "resumed"
        return "pending"

    def resume_recovery(self) -> None:
        with self._lock:
            rt = self.recovery_pending
            if not rt:
                raise SessionError("Nenhuma sessão em recuperação")
            if self.fsm.state == AppState.RECOVERY:
                self.fsm.transition(AppState.ACTIVE_SESSION)
            self.recovery_pending = None
            self.current = rt
            # A sessão continua a partir do ponto salvo (tempo fora não conta como foco)
            self.guard.set_allowlist(rt.apps)
            self.guard.set_enabled(rt.phase == "focus" or rt.break_mode != "free")
            self._last_tick = time.monotonic()
            self._start_thread()
            self._notify("recovery_resumed", "Sessão retomada",
                         f"{rt.profile_name}: {rt.remaining // 60} min restantes.", rt.session_id)

    def end_recovery(self) -> None:
        with self._lock:
            rt = self.recovery_pending
            if not rt:
                raise SessionError("Nenhuma sessão em recuperação")
            self.recovery_pending = None
            self.current = rt
            self._finish("interrupted", "Recuperação encerrada pelo usuário")

    # ------------------------------------------------------------------- emergência
    def emergency_request(self) -> dict:
        rt = self.current
        if not rt:
            raise SessionError("Nenhuma sessão ativa")
        wait = int(self.db.get_setting("recovery_wait_seconds", "60") or 60)
        self.emergency_pending_until = time.time() + wait
        self.db.add_event(rt.session_id, "emergency_requested", f"espera de {wait}s")
        return {"wait_seconds": wait, "pending_until": self.emergency_pending_until,
                "code_required": bool(self.db.get_setting("recovery_code_hash"))}

    def emergency_confirm(self, code: str = "") -> None:
        with self._lock:
            rt = self.current
            if not rt:
                raise SessionError("Nenhuma sessão ativa")
            if not self.emergency_pending_until:
                raise SessionError("Solicite a recuperação de emergência primeiro")
            if time.time() < self.emergency_pending_until:
                remaining = int(self.emergency_pending_until - time.time())
                raise SessionError(f"Aguarde {remaining}s antes de confirmar")
            digest = self.db.get_setting("recovery_code_hash")
            salt = self.db.get_setting("recovery_code_salt")
            if digest and not verify_code(code, digest, salt):
                raise SessionError("Código de recuperação inválido")
            self.emergency_pending_until = 0.0
            self.db.add_event(rt.session_id, "emergency_used", "sessão interrompida por emergência")
            self._finish("interrupted", "Recuperação de emergência")

    # ------------------------------------------------------------- extensão/sites
    def touch_extension(self, version: str | None = None) -> dict:
        self.extension_last_seen = time.time()
        if version:
            self.extension_version = str(version)[:20]
        if self.extension_error_logged and self.is_active():
            self.extension_error_logged = False
        return self.bridge_state()

    def bridge_state(self) -> dict:
        rt = self.current
        if not rt or self.fsm.state not in (AppState.ACTIVE_SESSION, AppState.BREAK):
            return {"active": False, "strict": False, "sites": [], "profile": None,
                    "remaining": 0, "phase": None}
        return {
            "active": True,
            "phase": rt.phase,
            "profile": rt.profile_name,
            "remaining": rt.remaining,
            "strict": rt.strict,
            "sites": rt.sites,
        }

    def sync_running_profile(self, profile_id: int) -> bool:
        """Aplica edições de perfil (apps/sites) à sessão em andamento, se não for rigorosa."""
        with self._lock:
            rt = self.current
            if not rt or rt.profile_id != int(profile_id) or rt.strict:
                return False
            profile = self.db.get_profile(rt.profile_id)
            if not profile:
                return False
            rt.apps, rt.sites = self._runtime_apps(profile)
            self.guard.set_allowlist(rt.apps)
            self._persist()
            self.db.add_event(rt.session_id, "allowlist_updated",
                              f"{len(rt.apps)} apps e {len(rt.sites)} sites liberados")
            return True

    def report_blocked_site(self, url: str, tab_id: int | None = None) -> dict:
        rt = self.current
        if not rt:
            return {"counted": False, "reason": "no_session"}
        rt.blocked_sites += 1
        self.db.add_event(rt.session_id, "site_blocked", url[:500])
        self._notify("site_blocked", "FocusLock — site bloqueado", url[:120], rt.session_id)
        return {"counted": True, "blocked_sites": rt.blocked_sites}

    def check_extension_health(self) -> None:
        """Detecta extensão desconectada durante sessão (bloqueio de sites inativo)."""
        rt = self.current
        if not rt or self.fsm.state == AppState.BREAK:
            return
        connected = (time.time() - self.extension_last_seen) < 8.0
        if not connected and not self.extension_error_logged:
            self.extension_error_logged = True
            self.db.add_event(rt.session_id, "extension_disconnected",
                              "Extensão do navegador não respondeu por 8s")
            self._notify("extension_disconnected", "Falha na proteção de navegação",
                         "A extensão do navegador está desconectada. O bloqueio de sites está inativo.")
