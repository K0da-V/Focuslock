import json
import sys
import urllib.error
import urllib.request

import pytest

from focuslock.api import ApiServer, AppContext
from focuslock.notifications import Notifier
from focuslock.process_guard import ProcessGuard
from focuslock.session import SessionManager


@pytest.fixture
def api(db):
    guard = ProcessGuard(dry_run=True)
    notifier = Notifier(enabled=False)
    sm = SessionManager(db, guard, notifier)
    tokens = {"ui_token": "ui-test", "bridge_token": "bridge-test"}
    ctx = AppContext(db=db, sessions=sm, guard=guard, notifier=notifier, tokens=tokens)
    server = ApiServer(ctx, port=0)
    server.start()
    yield server, sm
    sm._stop.set()
    server.stop()


def call(port, path, token=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST" if data else "GET")
    if token:
        req.add_header("X-FocusLock-Token", token)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode())


def test_exige_token(api):
    server, _ = api
    with pytest.raises(urllib.error.HTTPError) as exc:
        call(server.port, "/api/bootstrap")
    assert exc.value.code == 401


def test_bootstrap_e_criacao_de_perfil(api):
    server, _ = api
    boot = call(server.port, "/api/bootstrap", "ui-test")
    assert boot["profiles"] == []
    created = call(server.port, "/api/profiles", "ui-test",
                   {"name": "Trabalho", "default_minutes": 50})
    pid = created["profile"]["id"]
    assert pid
    added = call(server.port, "/api/apps", "ui-test",
                 {"profile_id": pid, "name": "Python", "exe_path": sys.executable})
    assert added["ok"] is True
    site = call(server.port, "/api/sites", "ui-test",
                {"profile_id": pid, "pattern": "https://docs.github.com/x", "include_subdomains": True})
    assert site["site"]["pattern"] == "docs.github.com"


def test_caminho_invalido_rejeitado(api):
    server, _ = api
    created = call(server.port, "/api/profiles", "ui-test", {"name": "P"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        call(server.port, "/api/apps", "ui-test",
             {"profile_id": created["profile"]["id"], "name": "X", "exe_path": r"C:\nao\existe.exe"})
    assert exc.value.code == 400


def test_sessao_pela_api_e_ponte(api):
    server, sm = api
    created = call(server.port, "/api/profiles", "ui-test", {"name": "Dev", "default_minutes": 25})
    pid = created["profile"]["id"]
    call(server.port, "/api/apps", "ui-test", {"profile_id": pid, "name": "Python", "exe_path": sys.executable})
    call(server.port, "/api/sites", "ui-test", {"profile_id": pid, "pattern": "github.com"})

    state = call(server.port, "/api/state", "ui-test")
    assert state["state"] == "IDLE"

    started = call(server.port, "/api/session/start", "ui-test",
                   {"profile_id": pid, "minutes": 5, "strict": True})
    assert started["ok"] is True
    sm._stop.set()

    state = call(server.port, "/api/state", "ui-test")
    assert state["state"] == "ACTIVE_SESSION"
    assert state["session"]["remaining"] == 300

    bridge = call(server.port, "/bridge/state", "bridge-test", {})
    assert bridge["active"] is True
    assert bridge["rules"][0]["action"]["type"] == "redirect"

    blocked = call(server.port, "/bridge/block", "bridge-test", {"url": "https://instagram.com/x"})
    assert blocked["counted"] is True
    assert blocked["blocked_sites"] == 1

    # modo rigoroso: encerrar pela API é recusado
    with pytest.raises(urllib.error.HTTPError) as exc:
        call(server.port, "/api/session/stop", "ui-test", {})
    assert exc.value.code == 409


def test_bridge_sem_token_de_bridge_falha(api):
    server, _ = api
    with pytest.raises(urllib.error.HTTPError) as exc:
        call(server.port, "/bridge/state", "ui-test", {})
    assert exc.value.code == 401


def test_perfil_inexistente_retorna_400(api):
    """Regressão do erro 'FOREIGN KEY constraint failed': vira mensagem clara."""
    server, _ = api
    with pytest.raises(urllib.error.HTTPError) as exc:
        call(server.port, "/api/apps", "ui-test",
             {"profile_id": 9999, "name": "X", "exe_path": "Notepad.exe"})
    assert exc.value.code == 400
    assert "Perfil não encontrado" in exc.value.read().decode()


def _perfil_pronto(server):
    pid = call(server.port, "/api/profiles", "ui-test", {"name": "Dev"})["profile"]["id"]
    call(server.port, "/api/apps", "ui-test",
         {"profile_id": pid, "name": "Python", "exe_path": sys.executable})
    return pid


def test_liberar_site_e_app_durante_sessao(api):
    server, sm = api
    pid = _perfil_pronto(server)
    call(server.port, "/api/session/start", "ui-test",
         {"profile_id": pid, "minutes": 5, "strict": False})
    sm._stop.set()

    call(server.port, "/api/sites", "ui-test",
         {"profile_id": pid, "pattern": "youtube.com", "include_subdomains": True})
    call(server.port, "/api/apps", "ui-test",
         {"profile_id": pid, "name": "Bloco de Notas", "exe_path": "Notepad.exe"})
    state = call(server.port, "/api/state", "ui-test")
    assert any(s["pattern"] == "youtube.com" for s in state["session"]["sites"])
    assert any(a["exe_path"].casefold() == "notepad.exe" for a in state["session"]["apps"])

    bridge = call(server.port, "/bridge/state", "bridge-test", {})
    assert bridge["active"] is True
    assert any(r["action"]["type"] == "allow" for r in bridge["rules"])

    call(server.port, "/api/session/stop", "ui-test", {})


def test_modo_rigoroso_nao_libera_durante_sessao(api):
    server, sm = api
    pid = _perfil_pronto(server)
    call(server.port, "/api/session/start", "ui-test",
         {"profile_id": pid, "minutes": 5, "strict": True})
    sm._stop.set()
    with pytest.raises(urllib.error.HTTPError) as exc:
        call(server.port, "/api/sites", "ui-test", {"profile_id": pid, "pattern": "youtube.com"})
    assert exc.value.code == 409


def test_bridge_hello_guarda_versao(api):
    server, sm = api
    r = call(server.port, "/bridge/hello", "bridge-test", {"version": "1.1.0"})
    assert r["ok"] is True
    assert sm.extension_version == "1.1.0"
