"""Notificações nativas do Windows (FR-014).

Usa o toast WinRT via PowerShell (sem dependências). Se o toast não puder ser
exibido (Windows sem notificações para scripts), o evento continua disponível
na interface e no histórico — nenhum erro silencioso.
"""
from __future__ import annotations

import shutil
import subprocess
import threading

_PS_TEMPLATE = r"""
$ErrorActionPreference = 'Stop'
try {{
  [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
  [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom, ContentType = WindowsRuntime] > $null
  $xml = New-Object Windows.Data.Xml.Dom.XmlDocument
  $xml.LoadXml('<toast><visual><binding template="ToastGeneric"><text>{title}</text><text>{body}</text></binding></visual></toast>')
  $toast = New-Object Windows.UI.Notifications.ToastNotification $xml
  [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Microsoft.Windows.PowerShell').Show($toast)
}} catch {{ exit 1 }}
"""


def _escape(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") \
        .replace("'", "&apos;").replace('"', "&quot;")


class Notifier:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self.last_error: str | None = None
        self._lock = threading.Lock()

    def toast(self, title: str, body: str) -> bool:
        if not self.enabled:
            return False
        powershell = shutil.which("powershell") or shutil.which("pwsh")
        if not powershell:
            self.last_error = "PowerShell não encontrado"
            return False
        script = _PS_TEMPLATE.format(title=_escape(title), body=_escape(body))
        try:
            result = subprocess.run(
                [powershell, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
                capture_output=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode != 0:
                self.last_error = (result.stderr or b"").decode("utf-8", "ignore")[:300]
                return False
            return True
        except (OSError, subprocess.SubprocessError) as exc:
            self.last_error = str(exc)
            return False
