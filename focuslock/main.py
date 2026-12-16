"""Bootstrap do aplicativo desktop: banco, servidor local e janela."""
from __future__ import annotations

import argparse
import atexit
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import config
from .api import ApiServer, AppContext
from .db import Database
from .notifications import Notifier
from .process_guard import ProcessGuard
from .session import SessionManager

_BROWSERS = [
    r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe",
    r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe",
    r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe",
    r"%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe",
]


def _find_browser() -> str | None:
    for raw in _BROWSERS:
        path = os.path.expandvars(raw)
        if os.path.isfile(path):
            return path
    return None


def open_window(url: str) -> bool:
    """Abre a interface como janela de aplicativo (sem barra de endereço)."""
    browser = _find_browser()
    if not browser:
        return False
    config.ensure_dirs()
    profile_dir = config.DATA_DIR / "ui-window"
    try:
        subprocess.Popen(
            [browser, f"--app={url}", f"--user-data-dir={profile_dir}",
             "--window-size=1280,880", "--no-first-run", "--no-default-browser-check",
             "--disable-features=Translate"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return True
    except OSError:
        return False


def _already_running() -> bool:
    try:
        import json
        info = json.loads(config.BRIDGE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    pid, port = int(info.get("pid") or 0), int(info.get("port") or 0)
    if not pid or not port or pid == os.getpid():
        return False
    try:
        import psutil
        return psutil.pid_exists(pid) and port > 0
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="FocusLock", description="FocusLock — concentração com bloqueio real")
    parser.add_argument("--no-window", action="store_true", help="não abrir a janela (modo headless/API)")
    parser.add_argument("--dry-run", action="store_true", help="não encerrar processos (modo simulação)")
    parser.add_argument("--port", type=int, default=config.DEFAULT_PORT, help="porta fixa (padrão: efêmera)")
    parser.add_argument("--url-only", action="store_true", help="imprimir a URL da interface e sair")
    args = parser.parse_args(argv)

    config.ensure_dirs()
    tokens = config.load_tokens()

    if _already_running():
        try:
            import json
            info = json.loads(config.BRIDGE_FILE.read_text(encoding="utf-8"))
            url = f"http://127.0.0.1:{int(info['port'])}/?token={info['ui_token']}"
            if args.url_only:
                print(url)
            elif not args.no_window:
                open_window(url)
            return 0
        except (OSError, ValueError, KeyError):
            pass

    db = Database(config.DB_PATH)
    notifier = Notifier(enabled=True)
    guard = ProcessGuard(dry_run=args.dry_run)
    sessions = SessionManager(db, guard, notifier)

    recovery = sessions.restore()
    if recovery == "pending":
        notifier.toast("FocusLock — sessão recuperada",
                       "Há uma sessão em andamento. Abra o FocusLock para decidir.")

    ctx = AppContext(db=db, sessions=sessions, guard=guard, notifier=notifier, tokens=tokens)
    server = ApiServer(ctx, port=args.port)
    port = server.start()
    config.save_runtime_info(port, os.getpid())

    url = f"http://127.0.0.1:{port}/?token={tokens['ui_token']}"
    if args.url_only:
        print(url)
    if not args.no_window and not args.url_only:
        if not open_window(url):
            import webbrowser
            webbrowser.open(url)

    def shutdown(*_):
        try:
            sessions._persist()  # preserva estado para recuperação (FR-010)
        finally:
            server.stop()
            db.close()
        sys.exit(0)

    atexit.register(lambda: server.stop())
    signal.signal(signal.SIGINT, shutdown)
    try:
        signal.signal(signal.SIGTERM, shutdown)
    except (AttributeError, ValueError):
        pass

    print(f"FocusLock em execução em http://127.0.0.1:{port}")
    print(f"Banco de dados: {config.DB_PATH}")
    if guard.dry_run:
        print("AVISO: modo simulação (--dry-run) — nenhum processo será encerrado.")

    try:
        while True:
            time.sleep(1)
            sessions.check_extension_health()
    except KeyboardInterrupt:
        shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
