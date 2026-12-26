# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The bodies an Extrude panel has to ask about, asked beside the window."""
import time

import FreeCAD as App
from PySide import QtCore

from hybriddesign import kernel_gate
from hybriddesign.ops import extrude


class ColumnWork(object):
    HERE_FACES = 130
    AHEAD_FACES = 800
    JOB_FACES = 400
    JOB_BODIES = 10
    NOT_TAKEN_S = 10.0
    LATE_S = 120.0
    WATCH_MS = 500
    TURN_MS = 15

    def __init__(self, panel):
        self.panel = panel
        self.round = 0
        self.column = None
        self.total = 0
        self._wanted = {}
        self._sent = set()
        self._chunks = []
        self._out = []
        self._here = []
        self._later = []
        self._token = 0
        self._moved = 0.0
        self._watch = QtCore.QTimer()
        self._watch.setInterval(self.WATCH_MS)
        self._watch.timeout.connect(self._look_after)

    def allow(self, column):
        return max(1, self.HERE_FACES // max(1, len(column.prism.Faces)))

    def heavy(self, column, bodies):
        return len(bodies) * len(column.prism.Faces) > self.AHEAD_FACES

    def waiting(self):
        return bool(self._wanted)

    def text(self):
        return "Looking at which bodies the extrude reaches: %d of %d" % (self.total - len(self._wanted), self.total)

    def look(self, column, bodies):
        if column is not self.column:
            self.forget()
            self.column = column
        wanted = dict((column._key(b), b) for b in bodies if not column.known(b))
        if set(wanted) != set(self._wanted):
            self.total = len(wanted)
        self._wanted = wanted
        new = [(k, b) for k, b in wanted.items() if k not in self._sent]
        if new:
            self._later = [row for row in self._later if row[0] not in wanted]
            self._chunks = self._cut_up(new) + self._chunks
            self._sent.update(k for k, _b in new)
            self._go_on()
        elif not wanted and bodies:
            self.round += 1
            return False
        return True

    def ahead(self, column, bodies):
        if column is not self.column:
            self.forget()
            self.column = column
        self._later = [(column._key(b), b) for b in bodies if not column.known(b) and column._key(b) not in self._sent]
        self._go_on()

    def forget(self):
        self._token += 1
        self._watch.stop()
        out, self._out = self._out, []
        for future, _chunk in out:
            self._withdraw(future)
        self._wanted, self._sent = {}, set()
        self._chunks, self._here, self._later = [], [], []
        self.column = None

    def _cut_up(self, rows):
        def faces(row):
            try:
                return row[1].Shape.countElement("Face")
            except Exception:
                return 1
        sized = sorted(((faces(r), n, r) for n, r in enumerate(rows)), key=lambda s: (-s[0], s[1]))
        chunks, chunk, held = [], [], 0
        for n, _i, row in sized:
            if chunk and (held + n > self.JOB_FACES or len(chunk) >= self.JOB_BODIES):
                chunks.append(chunk)
                chunk, held = [], 0
            chunk.append(row)
            held += n
        return chunks + ([chunk] if chunk else [])

    def _go_on(self):
        token = self._token
        QtCore.QTimer.singleShot(0, lambda: self._hand_out(token))

    def _hand_out(self, token):
        if token != self._token or self.panel._finished:
            return
        if not self._chunks and not self._out and not self._here and self._later:
            rows, self._later = self._later[:self.JOB_BODIES], self._later[self.JOB_BODIES:]
            rows = [r for r in rows if not self._known(r[1])]
            self._sent.update(k for k, _b in rows)
            self._chunks = self._cut_up(rows)
        if not self._chunks:
            if self._later and not self._out and not self._here:
                self._go_on()
            return
        chunk = self._chunks.pop(0)
        try:
            from hybriddesign.gui import compute_pool
            with extrude.hit_memo({}, stable=True):
                shapes, request = self.column.job([body for _key, body in chunk])
            future = compute_pool.submit("column", shapes, request, limit=self.LATE_S,
                                         callback=lambda value: self._answer(token, chunk, value))
        except Exception as exc:
            App.Console.PrintLog("[HD] extrude: %d bodies are looked at in the window: %s\n" % (len(chunk), exc))
            self._here += chunk
            self._turn_soon()
        else:
            self._out.append((future, chunk))
            self._moved = time.monotonic()
            self._watch.start()
        if self._chunks:
            self._go_on()

    def _known(self, body):
        with extrude.hit_memo({}, stable=True):
            return self.column is not None and self.column.known(body)

    def _answer(self, token, chunk, value):
        if token != self._token or self.panel._finished:
            return
        self._out = [row for row in self._out if row[1] is not chunk]
        self._moved = time.monotonic()
        value = value or {}
        rows = value.get("rows") if value.get("ok") else None
        if rows is None and not value.get("late"):
            App.Console.PrintLog("[HD] extrude: a geometry worker gave no answer (%s); the window goes on\n"
                                 % str(value.get("error"))[-300:])
            self._here += chunk
            self._turn_soon()
            return
        if rows is None:
            App.Console.PrintWarning("[HD] Extrude: the kernel gave no answer in %d s for %s: not cut\n" % (
                self.LATE_S, ", ".join(getattr(b, "Label", "?") for _k, b in chunk)))
            rows = [[]] * len(chunk)
        for (key, body), found in zip(chunk, rows):
            if isinstance(found, dict):
                App.Console.PrintLog("[HD] column through %s: %s\n" % (getattr(body, "Label", "?"), found.get("error")))
                found = []
            self.column.take(key, body, found)
        self._done([key for key, _body in chunk])

    def _withdraw(self, future):
        try:
            from hybriddesign.gui import compute_pool
            return compute_pool.pool().withdraw(future)
        except Exception as exc:
            App.Console.PrintLog("[HD] extrude: a job was not taken back: %s\n" % exc)
            return False

    def _look_after(self):
        if not self._out:
            self._watch.stop()
            return
        if any(future.taken.is_set() for future, _chunk in self._out):
            self._moved = time.monotonic()
        elif time.monotonic() - self._moved > self.NOT_TAKEN_S:
            back = [row for row in self._out if self._withdraw(row[0])]
            if back:
                App.Console.PrintLog("[HD] extrude: no geometry worker in %d s; the window goes on\n" % self.NOT_TAKEN_S)
            self._out = [row for row in self._out if row not in back]
            for _future, chunk in back:
                self._here += chunk
            self._turn_soon()

    def _turn_soon(self, ms=None):
        token = self._token
        QtCore.QTimer.singleShot(self.TURN_MS if ms is None else ms, lambda: self._turn(token))

    def _turn(self, token):
        if token != self._token or self.panel._finished or not self._here:
            return
        if kernel_gate.busy():
            self._turn_soon(200)
            return
        waited = [row for row in self._here if row[0] in self._wanted]
        key, body = row = (waited or self._here)[0]
        self._here.remove(row)
        with extrude.hit_memo({}, stable=True):
            allow, self.column.allow = self.column.allow, None
            try:
                self.column.of([body])
            finally:
                self.column.allow = allow
        self._done([key])
        if self._here:
            self._turn_soon()

    def _done(self, keys):
        waited = bool(self._wanted)
        for key in keys:
            self._sent.discard(key)
            self._wanted.pop(key, None)
        if waited and not self._wanted:
            self.round += 1
            self.panel.column_answered()
        elif waited:
            self.panel.column_goes_on()
        if self._later or self._chunks:
            self._go_on()
