"""Keep the free host from falling asleep, and show whether a monitor outside does it too.

Render stops a free service after 15 minutes without a request from outside and needs about a minute
to start it again. LINE waits two seconds for an answer, so the first message after a quiet spell was
lost without a trace (2027-01-01, 14:13). A request to our own public address counts as one from
outside. A monitor such as cron-job.org does the same and also wakes the service after a restart by
the host, when nobody in here is running yet.

``KEEP_AWAKE=0`` switches our own requests off, for example when several free services share the hours.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import urllib.request

logger = logging.getLogger("app")
BUILD_ID = "2027-01-01.1-nobody-sleeps-on-shift"
OWN_AGENT = "line-translator-keep-awake"
EVERY = 10 * 60             # Seconds between our own requests; the host gives up after 15 minutes.
RETRY = 60                  # A failed request is repeated early enough to try five times before that.
MONITORS = (("cron-job.org", "cron-job.org"), ("uptimerobot", "UptimeRobot"))


def _own_address() -> str:
    """Our public address, or nothing when the service does not run on a host that sleeps."""
    if os.environ.get("RENDER", "").lower() != "true" or os.environ.get("KEEP_AWAKE", "1") == "0":
        return ""
    address = (os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("PUBLIC_URL") or "").rstrip("/")
    return address if address.startswith("https://") else ""


def _ask(address: str) -> None:
    request = urllib.request.Request(address + "/health", headers={"User-Agent": OWN_AGENT})
    with urllib.request.urlopen(request, timeout=20) as answer:
        answer.read(1)


class KeepAwake:
    def __init__(self, ask=_ask, clock=time.time):
        self._ask, self._clock = ask, clock
        self._lock, self._thread = threading.Lock(), None
        self.own_at = 0.0                                   # Our last request that was answered.
        self.monitors: dict[str, float] = {}                # Name of an outside monitor -> its last visit.

    def visit(self, user_agent: str) -> None:
        """Somebody asked for /health: remember it when it is a monitor we know."""
        agent = str(user_agent or "").lower()
        for mark, name in MONITORS:
            if mark in agent:
                self.monitors[name] = self._clock()

    def once(self, address: str) -> int:
        """Ask our own public address; return the seconds to wait before the next request."""
        try:
            self._ask(address)
        except Exception as exc:
            logger.warning("[KeepAwake] own address did not answer: %s", type(exc).__name__)
            return RETRY
        self.own_at = self._clock()
        return EVERY

    def start(self) -> bool:
        address = _own_address()
        with self._lock:
            if not address or self._thread:
                return False
            self._thread = threading.Thread(target=self._run, args=(address,), name="keep-awake", daemon=True)
            self._thread.start()
            return True

    def _run(self, address: str) -> None:
        wait = EVERY
        while True:
            time.sleep(wait)
            wait = self.once(address)

    def report(self) -> dict:
        now = self._clock()
        return {"build": BUILD_ID, "own_requests": bool(self._thread),
                "own_seconds_ago": int(now - self.own_at) if self.own_at else None,
                "monitors_seconds_ago": {name: int(now - at) for name, at in self.monitors.items()}}

    def line(self, started: float) -> str:
        """One line for /速度: how long we have been awake and who keeps us awake."""
        now = self._clock()
        minutes = max(0, int((now - started) // 60))
        awake = f"{minutes // 60} 小時 {minutes % 60} 分" if minutes >= 60 else f"{minutes} 分鐘"
        recent = [f"{name} {int((now - at) // 60)} 分鐘前" for name, at in self.monitors.items() if now - at < 20 * 60]
        keeper = "、".join(recent) or ("沒偵測到，只靠自己每 10 分鐘叫一次" if self._thread else "沒偵測到")
        return f"🖥 伺服器已連續運作 {awake}｜外部喚醒：{keeper}"
