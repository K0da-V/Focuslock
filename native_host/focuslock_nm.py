"""Host de Native Messaging do FocusLock.

O navegador inicia este processo e conversa por stdin/stdout (protocolo de
4 bytes de tamanho + JSON UTF-8). Ele apenas faz ponte com o servidor local do
FocusLock, autenticado por token — nada é exposto na rede.
"""
from __future__ import annotations

import json
import os
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

MAX_MESSAGE = 1_000_000


def bridge_file() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "FocusLock"
    return base / "bridge.json"


def read_message():
    raw = sys.stdin.buffer.read(4)
    if len(raw) < 4:
        return None
    (length,) = struct.unpack("<I", raw)
    if length == 0 or length > MAX_MESSAGE:
        return None
    data = sys.stdin.buffer.read(length)
    try:
        return json.loads(data.decode("utf-8"))
    except ValueError:
        return None


def send_message(payload: dict) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(data)) + data)
    sys.stdout.buffer.flush()


class Desktop:
    def __init__(self) -> None:
        info = json.loads(bridge_file().read_text(encoding="utf-8"))
        self.port = int(info["port"])
        self.token = info["bridge_token"]

    def call(self, path: str, payload: dict | None = None, timeout: float = 4.0) -> dict:
        url = f"http://127.0.0.1:{self.port}/bridge/{path}"
        data = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(
            url, data=data,
            headers={"Content-Type": "application/json", "X-FocusLock-Token": self.token},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    try:
        desktop = Desktop()
        initial = desktop.call("state")
    except (OSError, ValueError, KeyError, urllib.error.URLError):
        return 1  # desktop indisponível: navegador vai reconectar depois

    send_message({"type": "state", **initial})
    last_payload = json.dumps(initial, sort_keys=True)
    stop = threading.Event()

    def reader() -> None:
        """Mensagens do navegador -> desktop (contagem de bloqueios)."""
        while not stop.is_set():
            msg = read_message()
            if msg is None:
                stop.set()
                return
            try:
                kind = msg.get("type")
                if kind == "block":
                    desktop.call("block", {"url": str(msg.get("url") or "")[:2000],
                                           "tab_id": msg.get("tab_id")})
                elif kind == "hello":
                    desktop.call("hello", {"version": str(msg.get("version") or "")[:20]})
                elif kind == "ping":
                    desktop.call("ping")
            except (OSError, ValueError, urllib.error.URLError):
                stop.set()
                return

    threading.Thread(target=reader, daemon=True).start()

    while not stop.is_set():
        time.sleep(1.0)
        try:
            state = desktop.call("state")
        except (OSError, ValueError, urllib.error.URLError):
            break  # desktop fechou
        payload = json.dumps(state, sort_keys=True)
        if payload != last_payload:
            last_payload = payload
            send_message({"type": "state", **state})
    return 1


if __name__ == "__main__":
    sys.exit(main())
