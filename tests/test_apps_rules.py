import sys
import urllib.error

import pytest

from focuslock import apps_scanner
from focuslock.api import ApiServer, AppContext
from focuslock.notifications import Notifier
from focuslock.process_guard import ProcessGuard
from focuslock.session import SessionManager


@pytest.fixture
def api(db):
    guard = ProcessGuard(dry_run=True)
    notifier = Notifier(enabled=False)
    sm = SessionManager(db, guard, notifier)
    tokens = {"ui_token": "ui", "bridge_token": "br"}
    ctx = AppContext(db=db, sessions=sm, guard=guard, notifier=notifier, tokens=tokens)
    server = ApiServer(ctx, port=0)
    server.start()
    yield server, sm
    sm._stop.set()
    server.stop()


def call(port, path, token="ui", body=None):
    import json
    import urllib.request
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST" if data else "GET")
    req.add_header("X-FocusLock-Token", token)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode())


def test_app_por_nome_de_processo(api):
    server, _ = api
    pid = call(server.port, "/api/profiles", body={"name": "P"})["profile"]["id"]
    r = call(server.port, "/api/apps", body={"profile_id": pid, "name": "Bloco de Notas",
                                             "exe_path": "Notepad.exe"})
    assert r["app"]["match_type"] == "name"
    assert r["app"]["exe_path"] == "Notepad.exe"


def test_app_com_aspas_e_espacos(api):
    server, _ = api
    pid = call(server.port, "/api/profiles", body={"name": "P"})["profile"]["id"]
    r = call(server.port, "/api/apps", body={"profile_id": pid, "name": "Python",
                                             "exe_path": f'  "{sys.executable}"  '})
    assert r["app"]["exe_path"].lower().endswith("python.exe")


def test_caminho_inexistente_ainda_rejeitado(api):
    server, _ = api
    pid = call(server.port, "/api/profiles", body={"name": "P"})["profile"]["id"]
    with pytest.raises(urllib.error.HTTPError) as exc:
        call(server.port, "/api/apps", body={"profile_id": pid, "name": "X",
                                             "exe_path": r"C:\nao\existe.exe"})
    assert exc.value.code == 400


def test_store_app_detectado():
    assert apps_scanner.is_store_app(r"C:\Program Files\WindowsApps\X\Notepad.exe") is True
    assert apps_scanner.is_store_app(r"C:\Program Files\App\app.exe") is False


def test_resolve_executavel_variações():
    assert apps_scanner.resolve_executable(f'"{sys.executable}"') == sys.executable
    assert apps_scanner.resolve_executable("python") is not None
    assert apps_scanner.resolve_executable("naoexiste_xyz_123.exe") is None


def test_guard_casa_por_nome():
    guard = ProcessGuard(dry_run=True)
    guard.set_allowlist([
        {"name": "Bloco de Notas", "exe_path": "Notepad.exe", "match_type": "name"},
        {"name": "App", "exe_path": r"C:\Apps\app.exe", "match_type": "path"},
    ])
    assert guard.is_allowed("Notepad.exe", r"C:\Program Files\WindowsApps\X\Notepad\Notepad.exe")
    assert guard.is_allowed("App.exe", r"C:\apps\app.exe")
    assert not guard.is_allowed("Calc.exe", r"C:\Program Files\WindowsApps\Y\Calc.exe")
