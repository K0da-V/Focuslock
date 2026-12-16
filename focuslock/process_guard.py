"""Aplicação da allowlist de processos durante uma sessão (FR-006).

Mecanismo real: enumeração periódica de processos (psutil -> APIs do Windows) e
encerramento dos processos não autorizados que iniciaram durante a sessão.
O Windows não expõe hook de "impedir criação de processo" sem driver de kernel,
portanto o bloqueio é reativo (latência de ~1 segundo), não preventivo.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import psutil

from . import config


class ProcessGuard:
    def __init__(self, dry_run: bool = False, cooldown_seconds: float = 20.0):
        self._lock = threading.RLock()
        self._allow_paths: set[str] = set()
        self._allow_names: set[str] = set()
        self._allow_store_names: set[str] = set()
        self.enabled = False
        self.dry_run = dry_run
        self.cooldown_seconds = cooldown_seconds
        self._cooldowns: dict[str, float] = {}
        self._protected_pids = self._compute_protected_pids()
        self.system_root = str(config.SYSTEM_ROOT).casefold()
        # Só processos criados depois deste instante são alvo (evita perder dados
        # de apps que já estavam abertos antes da sessão).
        self.only_after: float | None = None
        self.ui_window_markers: list[str] = [str(config.DATA_DIR / "ui-window").casefold()]
        self._own_users = self._compute_own_users()

    @staticmethod
    def _compute_own_users() -> set[str]:
        """Nomes curtos das contas do usuário atual (sem domínio, minúsculos)."""
        names: set[str] = set()
        try:
            names.add(psutil.Process(os.getpid()).username())
        except psutil.Error:
            pass
        for env in ("USERNAME",):
            if os.environ.get(env):
                names.add(os.environ[env])
        if os.environ.get("USERDOMAIN") and os.environ.get("USERNAME"):
            names.add(f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}")
        return {n.split("\\")[-1].casefold() for n in names if n}

    def _is_own_user(self, username: str) -> bool:
        """True só se o processo pertence à conta interativa do usuário.
        Serviços (SYSTEM, NT SERVICE\\…, LOCAL SERVICE) nunca são alvo."""
        short = (username or "").split("\\")[-1].casefold()
        return bool(short) and short in self._own_users

    # ------------------------------------------------------------------ setup
    def set_allowlist(self, apps: list[dict]) -> None:
        """apps: [{'name','exe_path','match_type'}]
        match_type='path' -> casa pelo caminho completo do executável.
        match_type='name' -> exe_path guarda o nome do processo (apps da Microsoft Store).
        """
        paths, names = set(), set()
        store_names = set()
        for app in apps:
            raw = (app.get("exe_path") or "").strip()
            if app.get("match_type", "path") == "path" and raw:
                paths.add(os.path.normcase(raw))
                # Apps da Store e atualizações que mudam a pasta: nesses casos o
                # nome do processo é o identificador estável (WindowsApps).
                if self._needs_name_fallback(raw):
                    names.add(os.path.normcase(os.path.basename(raw)))
                else:
                    store_names.add(os.path.normcase(os.path.basename(raw)))
            else:
                names.add(os.path.normcase(raw or (app.get("name") or "").strip()))
        with self._lock:
            self._allow_paths, self._allow_names = paths, names
            self._allow_store_names = store_names

    @staticmethod
    def _needs_name_fallback(path: str) -> bool:
        """Caminho instável (Store) ou inexistente (app atualizado/movido)."""
        norm = os.path.normcase(path)
        if norm.startswith(os.path.normcase(os.path.expandvars(r"%ProgramFiles%\WindowsApps"))):
            return True
        try:
            return not os.path.isfile(path)
        except OSError:
            return True

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self.enabled = enabled
            if not enabled:
                self._cooldowns.clear()

    def set_scope(self, only_after: float | None) -> None:
        """only_after=None -> considera todos; timestamp -> só processos novos."""
        with self._lock:
            self.only_after = only_after
            self._cooldowns.clear()

    def _compute_protected_pids(self) -> set[int]:
        pids: set[int] = set()
        try:
            me = psutil.Process(os.getpid())
            pids.add(me.pid)
            for parent in me.parents():
                pids.add(parent.pid)
        except psutil.Error:
            pass
        return pids

    def refresh_protected_pids(self) -> None:
        self._protected_pids = self._compute_protected_pids()

    # --------------------------------------------------------------- avaliação
    def is_protected(self, pid: int, name: str, exe: str, username: str = "") -> bool:
        if pid in self._protected_pids:
            return True
        lname = (name or "").casefold()
        if lname in config.PROTECTED_NAMES:
            return True
        # Navegadores nunca são encerrados: o bloqueio de sites é feito pela
        # extensão (URLs), e fechar o navegador perderia abas/URLs autorizadas.
        if lname in config.BROWSER_EXE_NAMES or lname == "msedgewebview2.exe":
            return True
        # Auxiliares de crash/atualização de navegadores também são intocáveis.
        if "crashpad" in lname or "crashhandler" in lname:
            return True
        # Antivírus/segurança: essenciais para o PC.
        if lname in config.SECURITY_EXE_NAMES:
            return True
        # Processos de serviços do sistema (sessão 0) nunca são alvo.
        user = (username or "").upper()
        if user in ("NT AUTHORITY\\SYSTEM", "SYSTEM", "NT AUTHORITY\\LOCAL SERVICE",
                    "LOCAL SERVICE", "NT AUTHORITY\\NETWORK SERVICE", "NETWORK SERVICE",
                    "SISTEMA"):
            return True
        return False

    def is_allowed(self, name: str, exe: str) -> bool:
        with self._lock:
            if not self._allow_paths and not self._allow_names and not self._allow_store_names:
                return False
            if exe and os.path.normcase(exe) in self._allow_paths:
                return True
            lname = os.path.normcase(name or "")
            if lname and lname in self._allow_names:
                return True
            # Regras por caminho aplicam-se também quando o Windows redireciona a
            # execução para a versão da Store (mesmo nome de processo, pasta
            # WindowsApps) — é o caso do Bloco de Notas/Paint no Windows 11.
            if lname and lname in self._allow_store_names and self._is_store_exe(exe):
                return True
            return False

    @staticmethod
    def _is_store_exe(exe: str) -> bool:
        if not exe:
            return True
        return os.path.normcase(exe).startswith(
            os.path.normcase(os.path.expandvars(r"%ProgramFiles%\WindowsApps")))

    def _is_ui_window(self, proc: psutil.Process, name: str) -> bool:
        """A janela do próprio FocusLock (navegador em modo app) nunca é alvo."""
        if not self.ui_window_markers or (name or "").casefold() not in config.BROWSER_EXE_NAMES:
            return False
        try:
            cmdline = " ".join(proc.cmdline()).casefold()
        except (psutil.Error, OSError):
            return False
        return any(marker in cmdline for marker in self.ui_window_markers)

    def _candidates(self) -> list[dict]:
        out = []
        for proc in psutil.process_iter(["pid", "name", "exe", "create_time", "username"]):
            try:
                info = proc.info
                pid = int(info["pid"])
                name = info.get("name") or ""
                exe = info.get("exe") or ""
                created = float(info.get("create_time") or 0.0)
                user = info.get("username") or ""
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            if pid == 0 or not name:
                continue
            if self.is_protected(pid, name, exe, user):
                continue
            if not self._is_own_user(user):
                continue  # serviço/outra conta: nunca é alvo
            if self.is_allowed(name, exe):
                continue
            if self.only_after and created and created < self.only_after - 2:
                continue  # já estava aberto antes da sessão
            if self._is_ui_window(proc, name):
                continue
            out.append({"pid": pid, "name": name, "exe_path": exe})
        return out

    def preflight(self) -> list[dict]:
        """Aplicativos não autorizados já abertos antes da sessão (não encerra nada)."""
        return self._candidates()

    def close_existing(self) -> list[dict]:
        """Encerra os apps não autorizados que já estavam abertos (confirmado pelo
        usuário). Devolve a lista encerrada para o FocusLock reabri-los no fim."""
        with self._lock:
            scope = self.only_after
            self.only_after = None
        try:
            candidates = self._candidates()
        finally:
            with self._lock:
                self.only_after = scope
        if self.dry_run:
            return candidates
        # encerra todos primeiro e só depois espera (rápido mesmo com dezenas de apps)
        targets: list[tuple[dict, psutil.Process]] = []
        for item in candidates:
            try:
                proc = psutil.Process(item["pid"])
                proc.terminate()
                targets.append((item, proc))
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue
        closed: list[dict] = []
        deadline = time.time() + 3.0
        for item, proc in targets:
            try:
                proc.wait(timeout=max(0.05, deadline - time.time()))
                closed.append(item)
            except psutil.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                    closed.append(item)
                except (psutil.Error, OSError):
                    pass
            except (psutil.Error, OSError):
                pass
        return closed

    def scan(self) -> list[dict]:
        """Encerra processos não autorizados. Devolve os que foram bloqueados agora."""
        with self._lock:
            if not self.enabled:
                return []
        blocked: list[dict] = []
        now = time.time()
        for item in self._candidates():
            key = os.path.normcase(item["exe_path"] or item["name"])
            with self._lock:
                last = self._cooldowns.get(key, 0.0)
                if now - last < self.cooldown_seconds:
                    continue
                self._cooldowns[key] = now
            if not self.dry_run:
                self._terminate(item["pid"])
            blocked.append(item)
        return blocked

    @staticmethod
    def _terminate(pid: int, timeout: float = 2.0) -> None:
        try:
            proc = psutil.Process(pid)
            proc.terminate()
            try:
                proc.wait(timeout=timeout)
            except psutil.TimeoutExpired:
                proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass

    def cleanup(self) -> None:
        """Fim de sessão: nenhuma ação destrutiva, apenas liberar estado."""
        self.set_enabled(False)
