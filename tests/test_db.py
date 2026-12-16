import time

from focuslock.models import Profile


def test_cria_e_lista_perfis(db):
    p = db.create_profile(Profile(id=None, name="Estudos", description="Foco"))
    assert p.id
    db.add_app(p.id, "Bloco de Notas", r"C:\Windows\notepad.exe")
    db.add_site(p.id, "docs.google.com", True)
    loaded = db.get_profile(p.id)
    assert loaded.name == "Estudos"
    assert len(loaded.apps) == 1
    assert loaded.sites[0].pattern == "docs.google.com"


def test_duplicar_perfil_copia_regras(db, profile):
    clone = db.duplicate_profile(profile.id, "Cópia")
    assert clone.id != profile.id
    assert [a.exe_path for a in clone.apps] == [a.exe_path for a in profile.apps]
    assert [s.pattern for s in clone.sites] == [s.pattern for s in profile.sites]


def test_sessao_e_estatisticas(db, profile):
    s = db.create_session(profile, 1500, strict=True)
    assert db.active_session().id == s.id
    s.focus_seconds = 1500
    s.ended_at = time.time()
    s.status = "completed"
    s.blocked_apps = 2
    db.update_session(s)
    assert db.active_session() is None
    stats = db.stats()
    assert stats["sessions_completed"] == 1
    assert stats["focus_seconds"] == 1500
    assert stats["blocked_apps"] == 2
    assert stats["top_profile"] == "Trabalho"


def test_settings_persistem(db):
    db.set_setting("notifications", "0")
    assert db.get_setting("notifications") == "0"
    db.set_setting("notifications", "1")
    assert db.all_settings()["notifications"] == "1"


def test_eventos_registrados(db, profile):
    s = db.create_session(profile, 60, False)
    db.add_event(s.id, "app_blocked", "steam.exe")
    events = db.recent_events(5)
    assert events[0].kind == "app_blocked"
    assert events[0].session_id == s.id
