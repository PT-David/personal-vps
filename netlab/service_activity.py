"""Track visible management pages, active requests and the shutdown boundary."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from math import ceil
from threading import Condition
import time

from local_lock import Busy
from probes import utc_now


VISIBLE_LEASE_SECONDS = 45
SHUTDOWN_SECONDS = 55


class ServiceActivity:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.guard = Condition()
        self.started = self.last_activity = clock()
        self.started_utc = utc_now()
        self.requests = self.writes = 0
        self.tabs = {}
        self.idle_minutes = 0
        self.working = False
        self.shutdown_stage = None
        self.shutdown_reason = None
        self.shutdown_deadline = None

    @contextmanager
    def request(self, *, interactive, write=False):
        with self.guard:
            if self.shutdown_stage:
                raise Busy("本地服务正在停止，请稍后重新双击 Start.cmd。")
            self.requests += 1
            self.writes += write
            if interactive:
                self.last_activity = self.clock()
        try:
            yield
        finally:
            with self.guard:
                self.requests -= 1
                self.writes -= write
                if interactive:
                    self.last_activity = self.clock()
                self.guard.notify_all()

    def configure_idle(self, minutes):
        with self.guard:
            if minutes != self.idle_minutes:
                self.idle_minutes = minutes
                self.last_activity = self.clock()
                self.guard.notify_all()

    def visible(self):
        # A CLI task that holds the probe lock also defers expiry.
        with self.guard:
            self.last_activity = self.clock()

    def _expire_tabs(self, now):
        for tab in [tab for tab, deadline in self.tabs.items() if deadline <= now]:
            self.last_activity = max(self.last_activity, self.tabs.pop(tab))

    def observe_tab(self, tab, visible):
        with self.guard:
            now = self.clock()
            self._expire_tabs(now)
            if visible:
                if tab not in self.tabs and len(self.tabs) >= 128:
                    self.tabs.pop(min(self.tabs, key=self.tabs.get))
                self.tabs[tab] = now + VISIBLE_LEASE_SECONDS
            elif self.tabs.pop(tab, None) is not None:
                self.last_activity = now

    def _observe_work(self, active, now):
        if self.working and not active:
            self.last_activity = now
        self.working = active

    def observe_work(self, active):
        with self.guard:
            self._observe_work(active, self.clock())

    def possibly_idle(self, seconds):
        with self.guard:
            return self._idle(self.clock(), seconds)

    def _idle(self, now, seconds):
        self._expire_tabs(now)
        return bool(seconds and not self.shutdown_stage and not self.requests and not self.tabs
                    and not self.working and now - self.last_activity >= seconds)

    def stop_if_idle(self, seconds, active):
        with self.guard:
            now = self.clock()
            if not self._idle(now, seconds):
                return False
            if active():
                self.last_activity = now
                return False
            self._start_shutdown("idle", now)
            return True

    def _start_shutdown(self, reason, now):
        self.shutdown_stage = "requested"
        self.shutdown_reason = reason
        self.shutdown_deadline = now + SHUTDOWN_SECONDS

    def stop(self):
        with self.guard:
            if self.shutdown_stage not in {None, "unconfirmed"}:
                return False
            self._start_shutdown("manual", self.clock())
            return True

    def set_shutdown_stage(self, stage):
        with self.guard:
            self.shutdown_stage = stage

    def wait_requests(self, seconds):
        with self.guard:
            return self.guard.wait_for(lambda: not self.requests, timeout=seconds)

    def state(self, *, monitor=False, job=None):
        with self.guard:
            now = self.clock()
            self._observe_work(bool(monitor or job), now)
            self._expire_tabs(now)
            shutdown = None
            if self.shutdown_stage:
                status = "stopping"
                shutdown = {"stage": self.shutdown_stage, "reason": self.shutdown_reason,
                            "timeout_s": SHUTDOWN_SECONDS, "remaining_s": max(0, ceil(self.shutdown_deadline - now))}
            elif job:
                status = "quick" if job.get("kind") == "quick" else "working"
            elif monitor:
                status = "monitor"
            else:
                status = "standby"
            idle = {"status": "disabled", "minutes": self.idle_minutes, "remaining_s": None, "expires_utc": None}
            if self.idle_minutes:
                if shutdown:
                    idle["status"] = "unknown"
                elif self.working or self.writes:
                    idle["status"] = "busy"
                elif self.tabs:
                    idle["status"] = "page_open"
                else:
                    remaining = max(0, ceil(self.last_activity + self.idle_minutes * 60 - now))
                    expires = datetime.now(timezone.utc) + timedelta(seconds=remaining)
                    idle.update(status="counting", remaining_s=remaining, expires_utc=expires.isoformat(timespec="seconds"))
            return {"status": status, "started_utc": self.started_utc,
                    "uptime_s": max(0, int(now - self.started)), "monitor": monitor, "job": job.get("kind") if job else None,
                    "idle": idle, "shutdown": shutdown}
