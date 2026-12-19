"""Per-sender wrong-PIN rate limiting and 24-hour lockout."""
from __future__ import annotations

import time

from printpost.core.state import StateStore


class LockoutTracker:
    """Locks out a sender for 24h after 5 wrong-PIN attempts within 1 hour."""

    def __init__(
        self,
        state: StateStore,
        max_attempts: int = 5,
        window_seconds: int = 3600,
        lockout_seconds: int = 86400,
    ):
        self.state = state
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.lockout_seconds = lockout_seconds

    def is_locked(self, sender: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        sender = sender.strip().lower()
        lockouts = self.state.get_lockouts()
        entry = lockouts.get(sender)
        if not entry:
            return False
        until = float(entry.get("locked_until", 0.0))
        if until > now:
            return True
        if until > 0:
            # Expired lockout: clean up
            lockouts.pop(sender, None)
            self.state.set_lockouts(lockouts)
        return False

    def record_failure(self, sender: str, now: float | None = None) -> bool:
        """Records a wrong-PIN attempt. Returns True if sender just became locked out."""
        now = time.time() if now is None else now
        sender = sender.strip().lower()
        lockouts = self.state.get_lockouts()
        entry = lockouts.get(sender, {"attempts": [], "locked_until": 0.0})

        cutoff = now - self.window_seconds
        attempts = [float(t) for t in entry.get("attempts", []) if float(t) >= cutoff]
        attempts.append(now)

        newly_locked = False
        locked_until = float(entry.get("locked_until", 0.0))
        if len(attempts) >= self.max_attempts and locked_until <= now:
            locked_until = now + self.lockout_seconds
            newly_locked = True

        lockouts[sender] = {"attempts": attempts, "locked_until": locked_until}
        self.state.set_lockouts(lockouts)
        return newly_locked

    def reset(self, sender: str) -> None:
        sender = sender.strip().lower()
        lockouts = self.state.get_lockouts()
        if sender in lockouts:
            lockouts.pop(sender, None)
            self.state.set_lockouts(lockouts)
