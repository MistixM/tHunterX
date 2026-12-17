"""Keeps outgoing messages within Telegram's limits."""
import threading
import time
from collections import deque


class RateLimited(Exception):
    def __init__(self, retry_after):
        super().__init__(f"rate limited for {retry_after:.0f} s")
        self.retry_after = retry_after


class RateLimiter:
    """At most `per_minute` sends in any 60 s, spaced by `min_interval` seconds.

    Short waits are slept through; longer than `max_wait` raises RateLimited.
    """

    def __init__(self, per_minute, min_interval=1.0, max_wait=10.0):
        self.min_interval = min_interval
        self.max_wait = max_wait
        self._slots = deque(maxlen=per_minute)  # times of the latest sends
        self._blocked_until = 0.0
        self._lock = threading.Lock()

    def wait(self):
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._blocked_until)
            if self._slots:
                slot = max(slot, self._slots[-1] + self.min_interval)
            if len(self._slots) == self._slots.maxlen:
                slot = max(slot, self._slots[0] + 60)
            if slot - now > self.max_wait:
                raise RateLimited(slot - now)
            self._slots.append(slot)
        time.sleep(slot - now)

    def block(self, seconds):
        """Telegram asked to pause (HTTP 429)."""
        with self._lock:
            self._blocked_until = max(self._blocked_until, time.monotonic() + seconds)
