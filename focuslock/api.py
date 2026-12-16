"""Servidor HTTP local: interface (token de UI) e ponte da extensão (token de bridge).

Escuta apenas em 127.0.0.1. Nenhuma porta é exposta externamente.
"""
from __future__ import annotations

import hmac
import json
import mimetypes
import os
import sqlite3
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import apps_scanner, config, sites
from .db import Database
from .models import Profile
from .notifications import Notifier
from .process_guard import ProcessGuard
from .session import SessionError, SessionManager, hash_code

MAX_BODY = 1_000_000


@dataclass
class AppContext:
    db: Database
    sessions: SessionManager
    guard: ProcessGuard
    notifier: Notifier
    tokens: dict
    port: int = 0


class _BadRequest(Exception):
    pass


def _json_response(handler: BaseHTTPRequestHandler, payload: dict | list, status: int = 200) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(data)
    except (ConnectionError, OSError):
        # cliente (extensão/host) desconectou no meio da resposta: não é erro do app
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = "FocusLock/1.0"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------------ infra
    @property
    def ctx(self) -> AppContext:
        return self.server.ctx  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):  # silencia log padrão (sem ruído)
        pass

    def _token(self) -> str:
        header = self.headers.get("X-FocusLock-Token") or ""
        if header:
            return header
        qs = parse_qs(urlsplit(self.path).query)
        return (qs.get("token") or [""])[0]

    def _auth(self, scope: str) -> bool:
        expected = self.ctx.tokens.get(scope + "_token", "")
        return bool(expected) and hmac.compare_digest(self._token(), expected)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise _BadRequest("payload grande demais")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw or b"{}")
        except ValueError as exc:
            raise _BadRequest("JSON inválido") from exc
        if not isinstance(data, dict):
            raise _BadRequest("JSON deve ser objeto")
        return data

    # ------------------------------------------------------------------ rotas
    def do_GET(self):
        path = urlsplit(self.path).path
        try:
            if path.startswith("/api/"):
                if not self._auth("ui"):
                    return _json_response(self, {"error": "não autorizado"}, 401)
                return self._api_get(path)
            if path == "/blockpage.html":
                return self._static(path)
            return self._static(path)
        except _BadRequest as exc:
            _json_response(self, {"error": str(exc)}, 400)
        except Exception as exc:  # erro nunca deve derrubar o servidor
            _json_response(self, {"error": f"erro interno: {exc}"}, 500)

    def do_POST(self):
        path = urlsplit(self.path).path
        try:
            body = self._body()
            if path.startswith("/bridge/"):
                if not self._auth("bridge"):
                    return _json_response(self, {"error": "não autorizado"}, 401)
                return self._bridge(path, body)
            if not self._auth("ui"):
                return _json_response(self, {"error": "não autorizado"}, 401)
            return self._api_post(path, body)
        except _BadRequest as exc:
            _json_response(self, {"error": str(exc)}, 400)
        except SessionError as exc:
            _json_response(self, {"error": str(exc)}, 409)
        except sqlite3.IntegrityError as exc:
            _json_response(self, {"error": f"registro inválido ({exc}). O perfil ou item pode ter sido excluído: recarregue a interface."}, 400)
        except (KeyError, TypeError, ValueError) as exc:
            _json_response(self, {"error": f"dados inválidos na requisição: {exc}"}, 400)
        except Exception as exc:
            _json_response(self, {"error": f"erro interno: {exc}"}, 500)

    # ------------------------------------------------------------------- GET
    def _api_get(self, path: str) -> None:
        ctx = self.ctx
        if path == "/api/bootstrap":
            settings = ctx.db.all_settings()
            settings.pop("recovery_code_hash", None)
            settings.pop("recovery_code_salt", None)
            settings.pop("active_runtime", None)
            settings["recovery_code_set"] = bool(ctx.db.get_setting("recovery_code_hash"))
            return _json_response(self, {
                "profiles": [p.to_dict() for p in ctx.db.list_profiles()],
                "state": ctx.sessions.state_payload(),
                "stats": ctx.db.stats(),
                "recent": [s.to_dict() for s in ctx.db.recent_sessions(12)],
                "settings": settings,
                "native_host_installed": native_host_installed(),
                "running": apps_scanner.running_processes(),
                "port": ctx.port,
            })
        if path == "/api/state":
            return _json_response(self, ctx.sessions.state_payload())
        if path == "/api/stats":
            return _json_response(self, ctx.db.stats())
        if path == "/api/apps/installed":
            qs = parse_qs(urlsplit(self.path).query)
            query = (qs.get("q") or [""])[0].casefold()
            refresh = (qs.get("refresh") or ["0"])[0] == "1"
            if refresh:
                apps_scanner.get_installed_apps(refresh=True)
            apps = apps_scanner.INDEX.search(query, limit=400)
            return _json_response(self, {"apps": apps, "total": apps_scanner.INDEX.count(),
                                         "status": apps_scanner.INDEX.status()})
        if path == "/api/apps/running":
            seen, out = set(), []
            for proc in apps_scanner.running_processes():
                exe = proc.get("exe_path") or ""
                name = proc.get("name") or ""
                if not name or name.casefold() in config.PROTECTED_NAMES:
                    continue
                key = (name.casefold(), exe.casefold())
                if key in seen:
                    continue
                seen.add(key)
                by_name = (not exe) or apps_scanner.is_store_app(exe)
                out.append({"name": name,
                            "exe_path": (Path(exe).name if by_name else exe),
                            "match_type": "name" if by_name else "path",
                            "label": name})
            out.sort(key=lambda a: a["label"].casefold())
            return _json_response(self, {"running": out[:200]})
        if path == "/api/events":
            return _json_response(self, {"events": [e.__dict__ for e in ctx.db.recent_events(50)]})
        return _json_response(self, {"error": "rota não encontrada"}, 404)

    # ------------------------------------------------------------------ POST
    def _api_post(self, path: str, body: dict) -> None:
        ctx, db, sessions = self.ctx, self.ctx.db, self.ctx.sessions

        if path == "/api/profiles":
            return self._save_profile(body)
        if path == "/api/profiles/delete":
            self._require_editable()
            db.delete_profile(int(body["id"]))
            return _json_response(self, {"ok": True})
        if path == "/api/profiles/duplicate":
            self._require_editable()
            clone = db.duplicate_profile(int(body["id"]), str(body.get("name") or "Cópia"))
            return _json_response(self, {"ok": bool(clone), "profile": clone.to_dict() if clone else None})
        if path == "/api/apps":
            self._require_editable()
            profile_id = int(body["profile_id"])
            if not db.get_profile(profile_id):
                raise _BadRequest("Perfil não encontrado (ele pode ter sido excluído). Recarregue a interface.")
            name = str(body.get("name") or "").strip()
            exe = str(body.get("exe_path") or "").strip()
            match_type = body.get("match_type") or "path"
            if not name or not exe:
                raise _BadRequest("nome e caminho são obrigatórios")
            if match_type == "name" or ("\\" not in exe and "/" not in exe and exe.lower().endswith(".exe")):
                # Regra por nome de processo (necessária para apps da Microsoft Store)
                match_type, exe = "name", Path(exe).name
            else:
                resolved = apps_scanner.resolve_executable(exe)
                if not resolved:
                    raise _BadRequest(
                        f"Executável não encontrado: {exe}. Use o caminho completo "
                        f"(ex.: C:\\\\Pasta\\\\app.exe) ou apenas o nome do processo (ex.: Notepad.exe).")
                exe = resolved
                if apps_scanner.is_store_app(resolved):
                    match_type, exe = "name", Path(resolved).name
            rule = db.add_app(profile_id, name, exe, match_type)
            sessions.sync_running_profile(profile_id)
            return _json_response(self, {"ok": True, "app": rule.__dict__})
        if path == "/api/apps/scan":
            started = apps_scanner.INDEX.start_scan(force=True)
            return _json_response(self, {"ok": True, "started": started,
                                         "status": apps_scanner.INDEX.status()})
        if path == "/api/apps/delete":
            self._require_editable()
            profile_id = db.app_profile_id(int(body["id"]))
            db.delete_app(int(body["id"]))
            if profile_id:
                sessions.sync_running_profile(profile_id)
            return _json_response(self, {"ok": True})
        if path == "/api/sites":
            self._require_editable()
            profile_id = int(body["profile_id"])
            if not db.get_profile(profile_id):
                raise _BadRequest("Perfil não encontrado (ele pode ter sido excluído). Recarregue a interface.")
            pattern = sites.normalize_pattern(str(body.get("pattern") or ""))
            if not pattern:
                raise _BadRequest("domínio inválido (ex.: github.com)")
            rule = db.add_site(profile_id, pattern, bool(body.get("include_subdomains", True)))
            sessions.sync_running_profile(profile_id)
            return _json_response(self, {"ok": True, "site": rule.__dict__})
        if path == "/api/sites/delete":
            self._require_editable()
            profile_id = db.site_profile_id(int(body["id"]))
            db.delete_site(int(body["id"]))
            if profile_id:
                sessions.sync_running_profile(profile_id)
            return _json_response(self, {"ok": True})
        if path == "/api/session/preflight":
            return _json_response(self, ctx.sessions.preflight(int(body["profile_id"])))
        if path == "/api/session/start":
            rt = sessions.start(int(body["profile_id"]), int(body["minutes"]),
                                bool(body.get("strict")), bool(body.get("close_existing")))
            return _json_response(self, {"ok": True, "session": rt.to_json()})
        if path == "/api/session/stop":
            sessions.stop(str(body.get("reason") or "Encerrada pelo usuário"))
            return _json_response(self, {"ok": True})
        if path == "/api/session/emergency/request":
            return _json_response(self, sessions.emergency_request())
        if path == "/api/session/emergency/confirm":
            sessions.emergency_confirm(str(body.get("code") or ""))
            return _json_response(self, {"ok": True})
        if path == "/api/recovery/resume":
            sessions.resume_recovery()
            return _json_response(self, {"ok": True})
        if path == "/api/recovery/end":
            sessions.end_recovery()
            return _json_response(self, {"ok": True})
        if path == "/api/settings":
            return self._save_settings(body)
        if path == "/api/security/code":
            return self._set_recovery_code(body)
        if path == "/api/nativehost/install":
            return self._install_native_host()
        if path == "/api/open":
            target = str(body.get("target") or "")
            folders = {"extension": Path(__file__).parent.parent / "extension",
                       "data": config.DATA_DIR}
            folder = folders.get(target)
            if not folder or not folder.exists():
                raise _BadRequest("pasta não encontrada")
            if hasattr(os, "startfile"):
                os.startfile(str(folder))  # abre o Explorer no Windows
            return _json_response(self, {"ok": True, "path": str(folder)})
        return _json_response(self, {"error": "rota não encontrada"}, 404)

    def _require_editable(self) -> None:
        if not self.ctx.sessions.can_edit():
            raise SessionError("Modo rigoroso ativo: alterações bloqueadas até o fim da sessão")

    def _save_profile(self, body: dict) -> None:
        db = self.ctx.db
        self._require_editable()
        name = str(body.get("name") or "").strip()
        if not name:
            raise _BadRequest("nome do perfil é obrigatório")
        profile_id = body.get("id")
        minutes = int(body.get("default_minutes") or 25)
        if not (1 <= minutes <= 480):
            raise _BadRequest("duração padrão deve ficar entre 1 e 480 minutos")
        pause_every = max(0, int(body.get("pause_every_minutes") or 0))
        pause_length = max(0, int(body.get("pause_length_minutes") or 0))
        if pause_every and not pause_length:
            raise _BadRequest("defina a duração da pausa")
        break_mode = body.get("break_mode") or "keep"
        if break_mode not in ("keep", "free"):
            break_mode = "keep"
        profile = Profile(
            id=int(profile_id) if profile_id else None, name=name,
            description=str(body.get("description") or "")[:500],
            default_minutes=minutes, strict_default=bool(body.get("strict_default")),
            pause_every_minutes=pause_every, pause_length_minutes=pause_length,
            break_mode=break_mode,
        )
        if profile.id:
            existing = db.get_profile(profile.id)
            if not existing:
                raise _BadRequest("perfil não encontrado")
            db.update_profile(profile)
        else:
            db.create_profile(profile)
        saved = db.get_profile(profile.id)
        return _json_response(self, {"ok": True, "profile": saved.to_dict()})

    def _save_settings(self, body: dict) -> None:
        db = self.ctx.db
        allowed = {"autostart", "recovery_policy", "notifications", "recovery_wait_seconds"}
        changed = {}
        for key, value in body.items():
            if key not in allowed:
                continue
            if key == "recovery_policy" and value not in ("ask", "resume", "end"):
                raise _BadRequest("política inválida")
            if key == "recovery_wait_seconds":
                value = str(max(10, min(600, int(value))))
            db.set_setting(key, str(value))
            changed[key] = value
        if "autostart" in changed:
            _set_autostart(changed["autostart"] == "1")
        return _json_response(self, {"ok": True, "settings": changed})

    def _set_recovery_code(self, body: dict) -> None:
        self._require_editable()
        code = str(body.get("code") or "")
        if len(code) < 4:
            raise _BadRequest("código deve ter ao menos 4 caracteres")
        digest, salt = hash_code(code)
        self.ctx.db.set_setting("recovery_code_hash", digest)
        self.ctx.db.set_setting("recovery_code_salt", salt)
        return _json_response(self, {"ok": True})

    def _install_native_host(self) -> None:
        script = Path(__file__).parent.parent / "native_host" / "install_native_host.ps1"
        if not script.exists():
            raise _BadRequest("instalador do host nativo não encontrado")
        import subprocess
        proc = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                              capture_output=True, text=True, timeout=120,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return _json_response(self, {"ok": proc.returncode == 0,
                                     "output": (proc.stdout or proc.stderr)[-1500:]})

    # ------------------------------------------------------------------ bridge
    def _bridge(self, path: str, body: dict) -> None:
        ctx = self.ctx
        if path == "/bridge/state":
            state = ctx.sessions.touch_extension()
            state["rules"] = sites.dnr_rules(state.get("sites", []))
            return _json_response(self, state)
        if path == "/bridge/hello":
            ctx.sessions.touch_extension(str(body.get("version") or "") or None)
            return _json_response(self, {"ok": True,
                                         "expected": config.extension_version()})
        if path == "/bridge/block":
            url = str(body.get("url") or "")[:2000]
            return _json_response(self, ctx.sessions.report_blocked_site(url, body.get("tab_id")))
        if path == "/bridge/ping":
            ctx.sessions.touch_extension()
            return _json_response(self, {"ok": True, "active": ctx.sessions.is_active()})
        return _json_response(self, {"error": "rota não encontrada"}, 404)

    # ---------------------------------------------------------------- estático
    def _static(self, path: str) -> None:
        rel = unquote(path).lstrip("/") or "index.html"
        if ".." in rel or rel.startswith("~"):
            return _json_response(self, {"error": "caminho inválido"}, 400)
        target = (config.UI_DIR / rel).resolve()
        if not str(target).startswith(str(config.UI_DIR.resolve())) or not target.is_file():
            target = config.UI_DIR / "index.html"
            if not target.is_file():
                return _json_response(self, {"error": "interface não encontrada"}, 404)
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix in (".html", ".js", ".css"):
            ctype += "; charset=utf-8"
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


# ---------------------------------------------------------------- utilidades
def native_host_installed() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
        for vendor in ("Google\\Chrome", "BraveSoftware\\Brave-Browser", "Microsoft\\Edge"):
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                     rf"Software\{vendor}\NativeMessagingHosts\{config.BRIDGE_HOST_NAME}")
                winreg.CloseKey(key)
                return True
            except FileNotFoundError:
                continue
    except ImportError:
        pass
    return False


def _set_autostart(enable: bool) -> None:
    if os.name != "nt":
        return
    import subprocess
    import sys
    run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE) as key:
            if enable:
                root = Path(__file__).parent.parent
                command = f'"{sys.executable}" "{root / "focuslock.py"}"'
                winreg.SetValueEx(key, "FocusLock", 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, "FocusLock")
                except FileNotFoundError:
                    pass
    except OSError:
        pass


class ApiServer:
    def __init__(self, ctx: AppContext, port: int = 0):
        self.ctx = ctx
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.ctx = ctx  # type: ignore[attr-defined]
        self.httpd.daemon_threads = True
        self.ctx.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="focuslock-http", daemon=True)

    @property
    def port(self) -> int:
        return self.httpd.server_address[1]

    def start(self) -> int:
        self._thread.start()
        return self.port

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
