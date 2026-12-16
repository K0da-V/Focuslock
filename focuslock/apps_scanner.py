"""Descoberta de aplicativos instalados e processos em execução (FR-002).

A indexação varre **todas as unidades locais** (C:, D:, E:, F:…) em background,
com limite de tempo e cache em disco, e ignora diretórios de sistema.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import threading
import time
from ctypes import wintypes
from pathlib import Path

import psutil

from . import config

SOFTWARE_DIR_HINTS = ("program", "app", "game", "jogo", "steam", "epic", "tools",
                      "software", "portable", "instalado", "installed", "bin")

_SKIP_DIR_NAMES = {
    "windows", "winsxs", "$recycle.bin", "system volume information", "recovery",
    "windowsapps", "common files", "installshield installation information",
    "windows defender", "windows nt", "windows mail", "windows media player",
    "internet explorer", "microsoft.net", "reference assemblies",
    "microsoft visual studio", "microsoft office", "microsoft shared",
    "windows kits", "temp", "tmp", "logs", "cache", "node_modules", ".git",
    "packages", "driverstore", "assembly", "servicing", "containers",
}

_SKIP_EXE_PREFIXES = (
    "unins", "setup", "update", "updater", "install", "crashpad", "crashreport",
    "vcredist", "vc_redist", "dotnet", "notification", "elevat", "broker",
    "report", "helper", "service", "uninstall",
)

_desc_cache: dict[str, str] = {}


def _file_description(path: str) -> str:
    """Lê FileDescription (nome amigável) do recurso de versão do .exe."""
    if path in _desc_cache:
        return _desc_cache[path]
    value = ""
    try:
        ver = ctypes.windll.version
        ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        size = ver.GetFileVersionInfoSizeW(path, None)
        if size:
            buf = ctypes.create_string_buffer(size)
            if ver.GetFileVersionInfoW(path, 0, size, buf):
                ptr = ctypes.c_void_p()
                length = ctypes.c_uint()
                if ver.VerQueryValueW(buf, "\\VarFileInfo\\Translation",
                                      ctypes.byref(ptr), ctypes.byref(length)):
                    if length.value >= 4:
                        langs = ctypes.cast(ptr, ctypes.POINTER(wintypes.WORD))
                        lang, codepage = langs[0], langs[1]
                        sub = f"\\StringFileInfo\\{lang:04x}{codepage:04x}\\FileDescription"
                        if ver.VerQueryValueW(buf, sub, ctypes.byref(ptr), ctypes.byref(length)):
                            if length.value:
                                value = ctypes.wstring_at(ptr, length.value).strip("\x00").strip()
    except Exception:
        value = ""
    _desc_cache[path] = value
    return value


def _drives() -> list[Path]:
    """Todas as unidades de disco locais visíveis (não só C:)."""
    out: list[Path] = []
    try:
        for part in psutil.disk_partitions(all=False):
            opts = (part.opts or "").lower()
            if "cdrom" in opts or not part.fstype:
                continue
            p = Path(part.mountpoint)
            if p.is_dir():
                out.append(p)
    except (OSError, psutil.Error):
        pass
    if not out:
        for letter in "CDEFGH":
            p = Path(f"{letter}:\\")
            if p.is_dir():
                out.append(p)
    return out


def _roots() -> list[Path]:
    roots: list[Path] = []
    for key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        p = os.environ.get(key)
        if p and Path(p).is_dir():
            roots.append(Path(p))
    local = os.environ.get("LOCALAPPDATA")
    if local and (Path(local) / "Programs").is_dir():
        roots.append(Path(local) / "Programs")
    return roots


def _walk_exes(root: Path, max_depth: int, deadline: float):
    root_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root):
        if time.monotonic() > deadline:
            return
        depth = len(Path(dirpath).parts) - root_depth
        dirnames[:] = [d for d in dirnames
                       if d.lower() not in _SKIP_DIR_NAMES and not d.startswith(".")]
        if depth >= max_depth:
            dirnames[:] = []
        for name in filenames:
            if not name.lower().endswith(".exe"):
                continue
            if name.lower().startswith(_SKIP_EXE_PREFIXES):
                continue
            yield Path(dirpath) / name


def _interesting_dirs(drive: Path, max_depth: int = 2) -> list[Path]:
    """Pastas de primeiro/segundo nível que costumam conter programas."""
    found: list[Path] = []
    try:
        for entry in drive.iterdir():
            if not entry.is_dir():
                continue
            low = entry.name.lower()
            if low in _SKIP_DIR_NAMES or low in ("users", "programdata"):
                continue
            if any(h in low for h in SOFTWARE_DIR_HINTS):
                found.append(entry)
                continue
            if max_depth > 1:
                try:
                    for sub in entry.iterdir():
                        if sub.is_dir() and any(h in sub.name.lower() for h in SOFTWARE_DIR_HINTS):
                            found.append(sub)
                except (OSError, PermissionError):
                    continue
    except (OSError, PermissionError):
        pass
    return found


_NOISE_DESC_PARTS = ("crash dump", "crash handler", "uninstall", "update helper",
                     "telemetry", "benchmark", "redistributable")


def _is_noise(name: str, exe: Path) -> bool:
    low = (name or "").casefold()
    if any(part in low for part in _NOISE_DESC_PARTS):
        return True
    path_low = str(exe).casefold()
    if "\\dotnet\\shared\\" in path_low or "\\shared\\microsoft.net\\" in path_low:
        return True
    return False


def scan_installed_apps(limit: int = 1500, time_budget: float = 45.0) -> list[dict]:
    """Varre todas as unidades locais procurando executáveis com nome amigável."""
    deadline = time.monotonic() + time_budget
    found: dict[str, dict] = {}

    def add(exe: Path) -> None:
        key = str(exe).casefold()
        if key in found:
            return
        desc = _file_description(str(exe))
        if not desc:
            return  # sem metadados = quase sempre componente interno
        if _is_noise(desc, exe):
            return
        found[key] = {"name": desc, "exe_path": str(exe), "source": exe.drive or ""}

    # 1) Diretórios oficiais de programas (rápido e confiável)
    for root in _roots():
        for exe in _walk_exes(root, 4, deadline):
            add(exe)
        if time.monotonic() > deadline:
            break

    # 2) Outras unidades / pastas de programas fora do padrão (D:\Jogos, E:\Apps…)
    if time.monotonic() < deadline:
        for drive in _drives():
            if time.monotonic() > deadline:
                break
            for base in _interesting_dirs(drive):
                for exe in _walk_exes(base, 3, deadline):
                    add(exe)

    # 3) Atalhos do Menu Iniciar (nomes amigáveis e apps que não estão nas
    #    pastas padrão; prioridade sobre os nomes vindos dos metadados do .exe)
    for item in start_menu_apps():
        key = item["exe_path"].casefold()
        found[key] = item

    apps = sorted(found.values(), key=lambda a: (a["name"].casefold(), a["exe_path"]))
    return apps[:limit]


# ------------------------------------------------------------------ índice em memória
class AppIndex:
    """Mantém a lista de programas em memória e reindexa em background."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._apps: list[dict] = []
        self._scanning = False
        self._loaded = False
        self._last_scan = 0.0
        self._started_at = 0.0
        self._error = ""

    # ------------------------------------------------------------------ cache
    def _cache_path(self) -> Path:
        return config.DATA_DIR / "apps_cache.json"

    def _load_cache(self) -> bool:
        try:
            data = json.loads(self._cache_path().read_text(encoding="utf-8"))
            apps = data.get("apps") or []
            if isinstance(apps, list) and apps:
                with self._lock:
                    self._apps = apps
                    self._last_scan = float(data.get("ts") or 0)
                    self._loaded = True
                return True
        except (OSError, ValueError):
            pass
        return False

    def _save_cache(self) -> None:
        try:
            config.ensure_dirs()
            with self._lock:
                payload = {"ts": time.time(), "apps": self._apps}
            self._cache_path().write_text(json.dumps(payload), encoding="utf-8")
        except OSError:
            pass

    # ------------------------------------------------------------------ scan
    def start_scan(self, force: bool = False) -> bool:
        with self._lock:
            if self._scanning:
                return False
            if not force and self._apps and time.time() - self._last_scan < 3600:
                return False
            self._scanning = True
            self._started_at = time.time()
            self._error = ""
        threading.Thread(target=self._scan_worker, name="focuslock-appscan", daemon=True).start()
        return True

    def _scan_worker(self) -> None:
        try:
            apps = scan_installed_apps()
            with self._lock:
                if apps:
                    self._apps = apps
                    self._last_scan = time.time()
                self._loaded = True
            self._save_cache()
        except Exception as exc:  # nunca deixar o índice quebrado
            with self._lock:
                self._error = str(exc)
        finally:
            with self._lock:
                self._scanning = False

    # ------------------------------------------------------------------ consulta
    def ensure_loaded(self) -> None:
        with self._lock:
            if self._loaded:
                return
        if not self._load_cache():
            self.start_scan()
            return
        if time.time() - self._last_scan > 86400:
            self.start_scan()

    def search(self, query: str = "", limit: int = 250) -> list[dict]:
        self.ensure_loaded()
        q = (query or "").casefold().strip()
        with self._lock:
            apps = list(self._apps)
        if q:
            apps = [a for a in apps if q in a["name"].casefold() or q in a["exe_path"].casefold()]
        return apps[:limit]

    def status(self) -> dict:
        with self._lock:
            return {"scanning": self._scanning, "count": len(self._apps),
                    "seconds": round(time.time() - self._started_at) if self._scanning else 0,
                    "error": self._error, "last_scan": self._last_scan}

    def count(self) -> int:
        with self._lock:
            return len(self._apps)


INDEX = AppIndex()


def get_installed_apps(refresh: bool = False) -> list[dict]:
    if refresh:
        INDEX.start_scan(force=True)
    INDEX.ensure_loaded()
    # durante um scan novo, devolve o que já existe em memória
    return INDEX.search("", limit=1500)


# --------------------------------------------------------------- caminho manual
STORE_ROOT = os.path.normcase(os.path.expandvars(r"%ProgramFiles%\WindowsApps"))


def is_store_app(path: str) -> bool:
    """Apps da Microsoft Store ficam em WindowsApps e não podem ser abertos como
    arquivo comum — nesses casos a autorização precisa ser por nome de processo."""
    return os.path.normcase(path or "").startswith(STORE_ROOT)


_PS_START_MENU = r"""
$ErrorActionPreference = 'SilentlyContinue'
$sh = New-Object -ComObject WScript.Shell
$dirs = @("$env:ProgramData\Microsoft\Windows\Start Menu\Programs",
          "$env:APPDATA\Microsoft\Windows\Start Menu\Programs")
$out = @()
foreach ($d in $dirs) {
  if (Test-Path $d) {
    Get-ChildItem -Path $d -Filter *.lnk -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
      $t = $sh.CreateShortcut($_.FullName).TargetPath
      if ($t -and $t.ToLower().EndsWith('.exe') -and (Test-Path $t)) {
        $out += [pscustomobject]@{ name = $_.BaseName; exe_path = $t }
      }
    }
  }
}
ConvertTo-Json -InputObject @($out) -Compress
"""


def start_menu_apps(timeout: float = 25.0) -> list[dict]:
    """Apps visíveis no Menu Iniciar (inclui atalhos de apps da Store)."""
    import subprocess

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", _PS_START_MENU],
            capture_output=True, text=True, timeout=timeout, creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    raw = (proc.stdout or "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    if isinstance(data, dict):
        data = [data]
    out = []
    for item in data or []:
        name = str(item.get("name") or "").strip()
        target = str(item.get("exe_path") or "").strip()
        if name and target and not _is_noise(name, Path(target)):
            out.append({"name": name, "exe_path": target, "source": Path(target).drive or ""})
    return out


def resolve_shortcut(path: str) -> str | None:
    """Resolve um atalho .lnk do Menu Iniciar/Área de Trabalho para o .exe alvo."""
    if not path.lower().endswith(".lnk"):
        return None
    import subprocess

    escaped = path.replace("'", "''")
    script = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('" + escaped +
              "'); if ($s.TargetPath) { $s.TargetPath }")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, timeout=15, creationflags=flags)
    except (OSError, subprocess.SubprocessError):
        return None
    target = (proc.stdout or "").strip()
    return target if target and Path(target).is_file() else None


def resolve_executable(raw: str) -> str | None:
    """Aceita 'C:\\App\\app.exe', com aspas, variáveis de ambiente, nome no PATH,
    atalho .lnk ou apenas 'app.exe'. Devolve o caminho absoluto validado ou None."""
    if not raw:
        return None
    value = raw.strip().strip('"').strip("'").strip()
    if not value:
        return None
    value = os.path.expandvars(os.path.expanduser(value))
    if value.lower().endswith(".lnk"):
        resolved = resolve_shortcut(value)
        return resolved
    candidates = [value]
    if not value.lower().endswith(".exe"):
        candidates.append(value + ".exe")
    for cand in candidates:
        p = Path(cand)
        if p.is_file():
            return str(p.resolve())
    which = shutil.which(value) or shutil.which(Path(value).name)
    if which:
        return str(Path(which).resolve())
    return None


# ------------------------------------------------------------ processos em execução
def running_processes() -> list[dict]:
    out = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            info = proc.info
            out.append({"pid": info["pid"], "name": info.get("name") or "",
                        "exe_path": info.get("exe") or ""})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return out
