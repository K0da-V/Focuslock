import time

import pytest

from focuslock.models import Profile
from focuslock.session import SessionError
from focuslock.state import AppState


def test_inicia_e_conclui(db, profile, manager):
    rt = manager.start(profile.id, 1, strict=False)
    assert manager.fsm.state is AppState.ACTIVE_SESSION
    assert manager.guard.enabled is True
    manager._stop.set()
    manager.advance(60)
    assert manager.fsm.state is AppState.IDLE
    assert manager.guard.enabled is False
    row = db.get_session(rt.session_id)
    assert row.status == "completed"
    assert db.active_session() is None


def test_duracao_invalida(db, profile, manager):
    with pytest.raises(SessionError):
        manager.start(profile.id, 0, strict=False)
    with pytest.raises(SessionError):
        manager.start(profile.id, 999, strict=False)


def test_perfil_sem_apps_nao_inicia(db):
    vazio = db.create_profile(Profile(id=None, name="Vazio"))
    from focuslock.notifications import Notifier
    from focuslock.process_guard import ProcessGuard
    from focuslock.session import SessionManager
    sm = SessionManager(db, ProcessGuard(dry_run=True), Notifier(enabled=False))
    with pytest.raises(SessionError):
        sm.start(vazio.id, 25, strict=False)


def test_modo_rigoroso_bloqueia_encerramento(db, profile, manager):
    manager.start(profile.id, 25, strict=True)
    manager._stop.set()
    assert manager.is_strict() is True
    assert manager.can_edit() is False
    with pytest.raises(SessionError):
        manager.stop()
    assert manager.fsm.state is AppState.ACTIVE_SESSION


def test_pausa_programada(db, manager):
    p = db.create_profile(Profile(id=None, name="Ciclo", default_minutes=60,
                                  pause_every_minutes=25, pause_length_minutes=5,
                                  break_mode="free"))
    db.add_app(p.id, "Notepad", r"C:\Windows\notepad.exe")
    manager.start(p.id, 60, strict=False)
    manager._stop.set()
    manager.advance(25 * 60)
    assert manager.fsm.state is AppState.BREAK
    assert manager.guard.enabled is False  # break_mode = free
    manager.advance(5 * 60 + 1)
    assert manager.fsm.state is AppState.ACTIVE_SESSION
    assert manager.guard.enabled is True


def test_emergencia_exige_espera(db, profile, manager):
    db.set_setting("recovery_wait_seconds", "30")
    manager.start(profile.id, 30, strict=True)
    manager._stop.set()
    info = manager.emergency_request()
    assert info["wait_seconds"] == 30
    with pytest.raises(SessionError):
        manager.emergency_confirm("")
    manager.emergency_pending_until = time.time() - 1
    manager.emergency_confirm("")
    assert manager.fsm.state is AppState.IDLE
    assert db.recent_sessions(1)[0].status == "interrupted"


def test_codigo_de_recuperacao(db, profile, manager):
    from focuslock.session import hash_code, verify_code
    digest, salt = hash_code("1234")
    db.set_setting("recovery_code_hash", digest)
    db.set_setting("recovery_code_salt", salt)
    assert verify_code("1234", digest, salt) is True
    assert verify_code("4321", digest, salt) is False
    manager.start(profile.id, 30, strict=True)
    manager._stop.set()
    manager.emergency_request()
    manager.emergency_pending_until = time.time() - 1
    with pytest.raises(SessionError):
        manager.emergency_confirm("errado")
    manager.emergency_confirm("1234")
    assert manager.fsm.state is AppState.IDLE


def test_recuperacao_apos_fechamento(db, profile, manager):
    from focuslock.notifications import Notifier
    from focuslock.process_guard import ProcessGuard
    from focuslock.session import SessionManager

    manager.start(profile.id, 30, strict=False)
    manager._stop.set()
    assert manager.current is not None

    # Simula reinício: novo processo lendo o mesmo banco
    sm2 = SessionManager(db, ProcessGuard(dry_run=True), Notifier(enabled=False))
    assert sm2.restore() == "pending"
    assert sm2.fsm.state is AppState.RECOVERY
    sm2.resume_recovery()
    assert sm2.fsm.state is AppState.ACTIVE_SESSION
    assert sm2.current.remaining > 0
    sm2._stop.set()
    if sm2._thread:
        sm2._thread.join(timeout=2)


def test_recuperacao_expirada_conclui(db, profile, manager):
    from focuslock.notifications import Notifier
    from focuslock.process_guard import ProcessGuard
    from focuslock.session import SessionManager

    manager.start(profile.id, 1, strict=False)
    manager._stop.set()
    # avança o início para 10 minutos atrás: sessão de 1 min já venceu
    manager.current.started_at -= 600
    manager._persist()

    sm2 = SessionManager(db, ProcessGuard(dry_run=True), Notifier(enabled=False))
    assert sm2.restore() == "expired"
    assert db.active_session() is None


def test_bloqueio_de_site_conta(db, profile, manager):
    manager.start(profile.id, 30, strict=False)
    manager._stop.set()
    r = manager.report_blocked_site("https://instagram.com/x")
    assert r["counted"] is True
    assert manager.current.blocked_sites == 1


def test_estado_da_ponte(db, profile, manager):
    assert manager.bridge_state()["active"] is False
    manager.start(profile.id, 30, strict=False)
    manager._stop.set()
    st = manager.bridge_state()
    assert st["active"] is True
    assert st["sites"][0]["pattern"] == "github.com"
    assert st["remaining"] == 1800


def test_apps_fechados_sao_reabertos_no_fim(db, profile, manager, tmp_path, monkeypatch):
    exe = tmp_path / "app-de-teste.exe"
    exe.write_bytes(b"MZ")
    manager.start(profile.id, 5, strict=False)
    manager._stop.set()
    manager.current.closed_apps = [{"name": "App de teste", "exe_path": str(exe)},
                                   {"name": "Inexistente", "exe_path": str(tmp_path / "nao-existe.exe")}]
    reabertos = []
    monkeypatch.setattr("os.startfile", lambda p: reabertos.append(p), raising=False)
    manager._finish("interrupted", "teste")
    # só o executável que ainda existe é reaberto, e a lista é limpa
    assert reabertos == [str(exe)]
    assert manager.fsm.state is AppState.IDLE
    eventos = [e.kind for e in db.recent_events(10)]
    assert "apps_reopened" in eventos


def test_close_existing_em_dry_run_nao_encerra(manager):
    # em modo simulação nada é encerrado, mas os candidatos são listados
    lista = manager.guard.close_existing()
    assert isinstance(lista, list)
    assert all("pid" in item for item in lista)


def test_close_existing_registra_apps_para_reabrir(db, profile, manager, monkeypatch):
    guard = manager.guard
    guard.dry_run = False
    fake = [{"pid": 111, "name": "Foo", "exe_path": r"C:\Foo\foo.exe"},
            {"pid": 112, "name": "Foo", "exe_path": r"C:\Foo\foo.exe"},
            {"pid": 113, "name": "Bar", "exe_path": ""}]
    monkeypatch.setattr(guard, "_candidates", lambda: list(fake))
    mortos = []

    class FakeProc:
        def __init__(self, pid):
            self.pid = pid

        def terminate(self):
            mortos.append(self.pid)

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    monkeypatch.setattr("focuslock.process_guard.psutil.Process", FakeProc)
    manager.start(profile.id, 5, strict=False, close_existing=True)
    manager._stop.set()
    assert sorted(mortos) == [111, 112, 113]
    # reabre uma vez por caminho único (o app sem caminho não pode ser reaberto)
    assert manager.current.closed_apps == [{"name": "Foo", "exe_path": r"C:\Foo\foo.exe"}]
