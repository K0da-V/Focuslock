import os
import tempfile

# Isola o diretório de dados ANTES de importar o pacote (config lê o env no import)
os.environ.setdefault("FOCUSLOCK_DATA_DIR", tempfile.mkdtemp(prefix="focuslock-tests-"))

import pytest  # noqa: E402

from focuslock.db import Database  # noqa: E402
from focuslock.models import AppRule, Profile, SiteRule  # noqa: E402
from focuslock.notifications import Notifier  # noqa: E402
from focuslock.process_guard import ProcessGuard  # noqa: E402
from focuslock.session import SessionManager  # noqa: E402


class FakeNotifier(Notifier):
    def __init__(self):
        super().__init__(enabled=False)
        self.sent: list[tuple[str, str]] = []

    def toast(self, title: str, body: str) -> bool:
        self.sent.append((title, body))
        return True


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "focuslock-test.db")
    yield database
    database.close()


@pytest.fixture
def profile(db):
    p = Profile(id=None, name="Trabalho", default_minutes=25)
    p = db.create_profile(p)
    db.add_app(p.id, "Notepad", r"C:\Windows\System32\notepad.exe", "path")
    db.add_site(p.id, "github.com", True)
    return db.get_profile(p.id)


@pytest.fixture
def manager(db):
    guard = ProcessGuard(dry_run=True)
    notifier = FakeNotifier()
    sm = SessionManager(db, guard, notifier)
    yield sm
    sm._stop.set()
    if sm._thread:
        sm._thread.join(timeout=3)
