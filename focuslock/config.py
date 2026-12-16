"""Configuração central do FocusLock (caminhos, tokens, listas de proteção)."""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

APP_NAME = "FocusLock"
APP_ID = "focuslock"
BRIDGE_HOST_NAME = "com.focuslock.bridge"

# FOCUSLOCK_DATA_DIR permite isolar instância (usado pelos testes).
DATA_DIR = Path(os.environ.get("FOCUSLOCK_DATA_DIR") or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME))
DB_PATH = DATA_DIR / "focuslock.db"
BRIDGE_FILE = DATA_DIR / "bridge.json"
UI_DIR = Path(__file__).parent / "ui"

DEFAULT_PORT = int(os.environ.get("FOCUSLOCK_PORT", "0"))  # 0 = porta efêmera

# --- Listas de proteção: nunca são encerradas durante uma sessão -----------------

SYSTEM_ROOT = Path(os.environ.get("SystemRoot", r"C:\Windows")).resolve()

PROTECTED_NAMES = {
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
    "services.exe", "lsass.exe", "svchost.exe", "dwm.exe", "explorer.exe",
    "taskhostw.exe", "sihost.exe", "ctfmon.exe", "fontdrvhost.exe", "spoolsv.exe",
    "audiodg.exe", "conhost.exe", "runtimebroker.exe", "searchhost.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe", "textinputhost.exe",
    "applicationframehost.exe", "lockapp.exe", "logonui.exe", "wmiprvse.exe",
    "securityhealthservice.exe", "msmpeng.exe", "nissrv.exe", "mpdefendercoreservice.exe",
    "securityhealthsystray.exe", "smartscreen.exe", "dllhost.exe", "backgroundtaskhost.exe",
    "searchprotocolhost.exe", "searchfilterhost.exe", "searchindexer.exe",
    "python.exe", "pythonw.exe", "py.exe", "focuslock.exe",
    "powershell.exe", "pwsh.exe", "cmd.exe", "windowsterminal.exe", "wt.exe",
}

# Processos que o guarda nunca deve considerar "distração" mesmo fora de C:\Windows
PROTECTED_PUBLISHERS = {"microsoft corporation"}

# Extensões consideradas "navegador" para checagem de cobertura da extensão
BROWSER_EXE_NAMES = {"brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe"}

# Pasta da extensão (para saber a versão carregada x versão em disco)
EXTENSION_DIR = Path(__file__).parent.parent / "extension"


def extension_version() -> str:
    try:
        data = json.loads((EXTENSION_DIR / "manifest.json").read_text(encoding="utf-8"))
        return str(data.get("version") or "")
    except (OSError, ValueError):
        return ""

# Segurança do PC: nunca encerrar antivírus/EDR (protegem a máquina)
SECURITY_EXE_NAMES = {
    "avp.exe", "avpui.exe", "kavfs.exe", "kavfswp.exe", "avastui.exe", "avastsvc.exe",
    "avgui.exe", "avgsvc.exe", "bdagent.exe", "bdservicehost.exe", "vsserv.exe",
    "ekrn.exe", "egui.exe", "mbam.exe", "mbamservice.exe", "sophosui.exe",
    "savservice.exe", "nortonsecurity.exe", "nortonservice.exe", "mcshield.exe",
    "mcuicnt.exe", "hipsui.exe", "msmpeng.exe", "mpdefendercoreservice.exe",
    "securityhealthservice.exe", "securityhealthsystray.exe", "smartscreen.exe",
    "defendersessionhelper.exe", "mpcmdrun.exe",
}


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def load_tokens() -> dict:
    """Cria/reutiliza tokens locais (UI e bridge) com permissão restrita."""
    ensure_dirs()
    if BRIDGE_FILE.exists():
        try:
            data = json.loads(BRIDGE_FILE.read_text(encoding="utf-8"))
            if data.get("ui_token") and data.get("bridge_token"):
                return data
        except (OSError, ValueError):
            pass
    data = {"ui_token": secrets.token_urlsafe(32), "bridge_token": secrets.token_urlsafe(32),
            "port": 0, "pid": 0}
    BRIDGE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    _restrict_permissions(BRIDGE_FILE)
    return data


def save_runtime_info(port: int, pid: int) -> None:
    data = load_tokens()
    data["port"], data["pid"] = port, pid
    BRIDGE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    _restrict_permissions(BRIDGE_FILE)


def _restrict_permissions(path: Path) -> None:
    """Remove herança e mantém acesso apenas para o usuário atual (best effort)."""
    if os.name != "nt":
        return
    try:
        import subprocess
        user = os.environ.get("USERNAME", "")
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
            check=False, capture_output=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass  # ACL é reforço, não requisito funcional
