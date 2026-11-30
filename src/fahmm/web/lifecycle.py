"""Single-process lifecycle for anonymous temporary workspaces."""

from __future__ import annotations

import re
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

from fahmm.web.jobs import JobQueue

_ID = re.compile(r"^[0-9a-f]{32}$")


class Sessions:
    def __init__(
        self, root: Path, queue: JobQueue, *, idle_seconds: int, clock: Callable = time.time
    ):
        if type(idle_seconds) is not int or idle_seconds < 10:
            raise ValueError("Session lifetime must be at least 10 seconds")
        self.directory = Path(root).resolve() / "sessions"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.queue, self.idle_seconds, self.clock = queue, idle_seconds, clock
        self._locks: dict[str, threading.RLock] = {}
        self._lock = threading.Lock()

    def lock_for(self, owner: str) -> threading.RLock:
        if not isinstance(owner, str) or not _ID.fullmatch(owner):
            raise ValueError("Invalid session identifier")
        with self._lock:
            return self._locks.setdefault(owner, threading.RLock())

    def create(self, owner: str) -> None:
        self.queue.create_session(owner, self.clock() + self.idle_seconds)

    def touch(self, owner: str) -> bool:
        now = self.clock()
        return self.queue.touch_session(owner, now, now + self.idle_seconds)

    def _remove_workspace(self, owner: str) -> bool:
        target = self.directory / owner
        if target.is_symlink() or (hasattr(target, "is_junction") and target.is_junction()):
            return False
        if target.exists():
            if target.resolve().parent != self.directory:
                return False
            shutil.rmtree(target)
        return True

    def end(self, owner: str) -> bool:
        with self.lock_for(owner):
            if not self.queue.session_is_idle(owner) or not self._remove_workspace(owner):
                return False
            return self.queue.forget_idle_session(owner)

    def cleanup(self) -> int:
        """Remove only expired sessions without queued or running work.

        Locks coordinate only threads in this process. Do not use multiple web
        processes or an external worker with this prototype cleanup mechanism.
        """
        now = self.clock()
        count = 0
        for owner in self.queue.expired_sessions(now):
            with self.lock_for(owner):
                if not self.queue.session_is_expired_and_idle(owner, now):
                    continue
                try:
                    if self._remove_workspace(owner) and self.queue.forget_expired_session(
                        owner, now
                    ):
                        count += 1
                except OSError:
                    # Leave the expired database entry so a later sweep can retry.
                    continue
        return count
