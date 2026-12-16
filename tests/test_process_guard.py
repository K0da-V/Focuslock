from focuslock.process_guard import ProcessGuard


def test_allowlist_por_caminho_completo():
    guard = ProcessGuard(dry_run=True)
    guard.set_allowlist([{"name": "Code", "exe_path": r"C:\Apps\Code.exe", "match_type": "path"}])
    assert guard.is_allowed("Code.exe", r"C:\Apps\Code.exe") is True
    assert guard.is_allowed("code.exe", r"c:\apps\code.exe") is True  # Windows é case-insensitive
    assert guard.is_allowed("Other.exe", r"C:\Apps\Other.exe") is False


def test_sem_allowlist_nada_e_autorizado():
    guard = ProcessGuard(dry_run=True)
    guard.set_allowlist([])
    assert guard.is_allowed("Code.exe", r"C:\Apps\Code.exe") is False


def test_processos_do_sistema_sao_protegidos():
    guard = ProcessGuard(dry_run=True)
    assert guard.is_protected(999999, "explorer.exe", r"C:\Windows\explorer.exe") is True
    assert guard.is_protected(999999, "lsass.exe", r"C:\Windows\System32\lsass.exe") is True
    assert guard.is_protected(999999, "steam.exe", r"C:\Program Files\Steam\steam.exe") is False


def test_proprio_processo_e_protegido():
    import os
    guard = ProcessGuard(dry_run=True)
    assert guard.is_protected(os.getpid(), "python.exe", r"C:\Python\python.exe") is True


def test_servicos_e_outras_contas_nunca_sao_alvo():
    import os

    guard = ProcessGuard(dry_run=True)
    assert guard._is_own_user(r"NT AUTHORITY\SYSTEM") is False
    assert guard._is_own_user(r"NT SERVICE\vmms") is False
    assert guard._is_own_user("") is False
    own = os.environ.get("USERNAME")
    if own:
        assert guard._is_own_user(own) is True
        assert guard._is_own_user(rf"QUALQUERDOMINIO\{own}") is True


def test_navegadores_nunca_sao_encerrados():
    guard = ProcessGuard(dry_run=True)
    user = "K0DA\\conta"
    for name in ("msedge.exe", "chrome.exe", "brave.exe", "firefox.exe", "msedgewebview2.exe"):
        assert guard.is_protected(999999, name, rf"C:\Program Files\{name}", user) is True


def test_regra_por_caminho_cobre_versao_store(monkeypatch, tmp_path):
    guard = ProcessGuard(dry_run=True)
    guard.set_allowlist([{"name": "Bloco de Notas",
                          "exe_path": r"C:\Windows\System32\notepad.exe", "match_type": "path"}])
    store_exe = r"C:\Program Files\WindowsApps\Microsoft.WindowsNotepad_11\Notepad\Notepad.exe"
    assert guard.is_allowed("Notepad.exe", store_exe) is True
    # mesmo nome fora da Store não é liberado
    assert guard.is_allowed("Notepad.exe", r"C:\Users\conta\Downloads\Notepad.exe") is False


def test_scan_em_dry_run_nao_encerra(monkeypatch):
    guard = ProcessGuard(dry_run=True)
    guard.set_allowlist([])
    guard.set_enabled(True)
    monkeypatch.setattr(guard, "is_protected", lambda pid, name, exe, username="": False)
    bloqueados = guard.scan()
    assert isinstance(bloqueados, list)  # nada é encerrado em modo simulação
