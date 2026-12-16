"""Máquina de estados do FocusLock (FR-005 / seção 9)."""
from __future__ import annotations

import threading
from enum import Enum


class AppState(str, Enum):
    IDLE = "IDLE"
    CONFIGURING = "CONFIGURING"
    READY = "READY"
    ACTIVE_SESSION = "ACTIVE_SESSION"
    BREAK = "BREAK"
    COMPLETED = "COMPLETED"
    INTERRUPTED = "INTERRUPTED"
    RECOVERY = "RECOVERY"
    ERROR = "ERROR"


# Transições permitidas (seção 9 do documento de requisitos)
ALLOWED_TRANSITIONS: dict[AppState, set[AppState]] = {
    AppState.IDLE: {AppState.CONFIGURING, AppState.RECOVERY},
    AppState.CONFIGURING: {AppState.READY, AppState.IDLE},
    AppState.READY: {AppState.ACTIVE_SESSION, AppState.IDLE, AppState.CONFIGURING},
    AppState.ACTIVE_SESSION: {AppState.BREAK, AppState.COMPLETED, AppState.INTERRUPTED,
                              AppState.RECOVERY, AppState.ERROR},
    AppState.BREAK: {AppState.ACTIVE_SESSION, AppState.INTERRUPTED, AppState.ERROR},
    AppState.RECOVERY: {AppState.ACTIVE_SESSION, AppState.COMPLETED, AppState.INTERRUPTED, AppState.IDLE},
    AppState.ERROR: {AppState.ACTIVE_SESSION, AppState.INTERRUPTED, AppState.IDLE},
    AppState.COMPLETED: {AppState.IDLE, AppState.RECOVERY},
    AppState.INTERRUPTED: {AppState.IDLE, AppState.RECOVERY},
}


class InvalidTransition(RuntimeError):
    def __init__(self, current: AppState, target: AppState):
        super().__init__(f"Transição inválida: {current.value} -> {target.value}")
        self.current, self.target = current, target


class StateMachine:
    """Estado único e autoritativo do aplicativo (vive no backend, não na UI)."""

    def __init__(self, initial: AppState = AppState.IDLE):
        self._lock = threading.RLock()
        self._state = initial
        self._history: list[tuple[float, AppState, AppState]] = []

    @property
    def state(self) -> AppState:
        with self._lock:
            return self._state

    def can(self, target: AppState) -> bool:
        with self._lock:
            return target in ALLOWED_TRANSITIONS.get(self._state, set())

    def transition(self, target: AppState) -> AppState:
        import time
        with self._lock:
            if target == self._state:
                return self._state
            if not self.can(target):
                raise InvalidTransition(self._state, target)
            self._history.append((time.time(), self._state, target))
            self._state = target
            return self._state

    def history(self) -> list[tuple[float, AppState, AppState]]:
        with self._lock:
            return list(self._history)
