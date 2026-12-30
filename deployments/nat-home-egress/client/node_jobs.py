"""Cancellable, synchronous-to-the-caller node operations. Only Tk's owner dispatches events."""

from copy import deepcopy
from threading import Event
import tkinter as tk

from common import Refused


class _Approval:
    """One last main-thread validation after staging and before the atomic rename."""

    def __init__(self):
        self.ready = Event()
        self.answer = Event()
        self.accepted = False

    def request(self):
        self.ready.set()
        if not self.answer.wait(30) or not self.accepted:
            raise Refused("核对期间来源改变，请重新刷新")


class Request:
    """The selection, window *object* (Tcl paths can be reused) and immutable draft revision."""

    def __init__(self, app, owner, selected=lambda: True):
        self.app, self.owner, self.selected = app, owner, selected
        self.view = app.tabs.select()
        self.stage = app.stage
        self.source = app.draft
        self.project = self.source.project
        self.stamp = self.version()
        self.closed = False
        self.reopen = None

    def version(self):
        d = self.app.draft
        return d.base, d.token, d.sid

    def current(self):
        app, owner = self.app, self.owner
        try:
            return (
                not self.closed
                and self.source is app.draft
                and self.project is app.draft.project
                and self.stamp == self.version()
                and app.tabs.select() == self.view
                and app.stage == self.stage
                and owner.winfo_exists()
                and app.root.nametowidget(str(owner)) is owner
                and self.selected()
            )
        except (KeyError, tk.TclError):
            return False

    def run(self, work, approval=None):
        app, root = self.app, self.app.root
        if app.busy or not self.current():
            return None
        complete = tk.BooleanVar(root)
        app.busy, app.node_task = True, self
        job = app.pool.submit(work)

        def poll():
            if approval and approval.ready.is_set() and not approval.answer.is_set():
                approval.accepted = self.current()
                approval.answer.set()
            if job.done():
                complete.set(True)
            else:
                root.after(8, poll)

        try:
            root.after(0, poll)
            # Keep existing dialog response, keyboard behavior and exception handling.
            # No Tk calls from executor threads and no nested update() or busy spin.
            root.wait_variable(complete)
            if (approval and approval.accepted) or self.current():
                return job.result()
        finally:
            if approval:
                approval.answer.set()
            # Future.result() can keep this frame in the exception traceback. Drop the
            # Tk variable here so a later worker GC cannot run its Tcl finalizer.
            poll = complete = job = None
            app.busy, app.node_task = False, None
            if self.closed:
                root.after_idle(app.close)
            elif self.reopen:
                root.after_idle(self.reopen)

    def commit(self, view, check, message, ids):
        if not self.current():
            return False
        work = deepcopy(self.source)
        approval = _Approval()

        def apply():
            def validate():
                check()
                work._check()
                approval.request()

            old = work.project
            work.change(view, before_replace=validate)
            if old is work.project:
                check()
                work._check()
            return work

        if self.run(apply, approval) is None:
            return False
        # The rename is the point of no return. Never copy an obsolete state into
        # another editor if the user navigated while the filesystem finished.
        current = self.current()
        if self.app.draft is self.source and self.source.project is self.project:
            d = self.source
            d.project, d.token, d.stacks = work.project, work.token, work.stacks
            if current:
                d.sid = work.sid
            self.app.edited(message, node_ids=ids if current else None)
        return current
