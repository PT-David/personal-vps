"""Track passive management activity and protect the idle shutdown boundary."""
from contextlib import contextmanager
from threading import Lock
import time

from local_lock import Busy
from probes import utc_now


class ServiceActivity:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.guard = Lock()
        self.started = self.last_activity = clock()
        self.started_utc = utc_now()
        self.requests = 0
        self.stopping = False

    @contextmanager
    def request(self, *, interactive):
        with self.guard:
            if self.stopping:
                raise Busy("本地服务正在停止，请稍后重新运行 Start.cmd。")
            self.requests += 1
            if interactive:
                self.last_activity = self.clock()
        try:
            yield
        finally:
            with self.guard:
                self.requests -= 1
                if interactive:
                    self.last_activity = self.clock()

    def visible(self):
        with self.guard:
            self.last_activity = self.clock()

    def possibly_idle(self, seconds):
        with self.guard:
            return self._idle(self.clock(), seconds)

    def _idle(self, now, seconds):
        return bool(seconds and not self.stopping and not self.requests and now - self.last_activity >= seconds)

    def stop_if_idle(self, seconds, active):
        with self.guard:
            now = self.clock()
            if not self._idle(now, seconds):
                return False
            if active():
                # A subsequent quiet interval must start after active work is observed.
                self.last_activity = now
                return False
            self.stopping = True
            return True

    def stop(self):
        with self.guard:
            if self.stopping:
                return False
            self.stopping = True
            return True

    def state(self, *, monitor=False, job=None):
        with self.guard:
            if self.stopping:
                status = "stopping"
            elif job:
                status = "quick" if job.get("kind") == "quick" else "working"
            elif monitor:
                status = "monitor"
            else:
                status = "standby"
            return {"status": status, "started_utc": self.started_utc,
                    "uptime_s": max(0, int(self.clock() - self.started)),
                    "monitor": monitor, "job": job.get("kind") if job else None}
