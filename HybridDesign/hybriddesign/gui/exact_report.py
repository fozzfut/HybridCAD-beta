# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Bounded, read-only evidence for one background exact operation."""
import json
import time
import uuid


class Report:
    MAX_BATCHES = 32
    MAX_ROWS = 256

    def __init__(self, started=None, clock=None):
        self.clock = clock or time.perf_counter
        self.started = self.clock() if started is None else started
        self.id = uuid.uuid4().hex
        self.stages = {}
        self.batches = []
        self.errors = []
        self.omitted_batches = 0
        self.finished = None

    def problem(self, phase, error):
        self.errors.append({"phase": phase, "error": str(error)})
        del self.errors[32:]

    def slice(self, stage, seconds):
        entry = self.stages.setdefault(stage, {"count": 0, "sum_ms": 0.0, "max_ms": 0.0})
        elapsed = seconds * 1000.0
        entry["count"] += 1
        entry["sum_ms"] += elapsed
        entry["max_ms"] = max(entry["max_ms"], elapsed)

    def begin_batch(self, expected, statistics=None):
        if len(self.batches) >= self.MAX_BATCHES:
            self.omitted_batches += 1
            return None
        record = {"expected": expected, "attempts": [], "before": None,
                  "process_delta": None, "status_complete": False}
        self.batches.append(record)
        if statistics is not None:
            try:
                record["before"] = dict(statistics())
            except Exception as error:
                self.problem("statistics_before", error)
        return record

    def capture(self, record, batch, phase):
        if record is None:
            return
        try:
            rows = batch.status()
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError("native status must be a list of dictionaries")

            copied = json.loads(json.dumps(rows[:self.MAX_ROWS], allow_nan=False))
            complete = (len(rows) == record["expected"] and len(rows) <= self.MAX_ROWS
                        and all(isinstance(row.get("object"), str) and "state" in row for row in rows)
                        and len({row["object"] for row in rows}) == len(rows))
            attempt = {"phase": phase, "rows": copied, "omitted": max(0, len(rows) - len(copied)),
                       "complete": complete}
            if len(record["attempts"]) < self.MAX_BATCHES:
                record["attempts"].append(attempt)
            else:
                self.problem("status", "too many refresh attempts; evidence truncated")
            record["status_complete"] = complete
        except Exception as error:
            record["status_complete"] = False
            self.problem("status_" + phase, error)

    def counters(self, record, statistics):
        if record is None or statistics is None:
            return
        try:
            after = dict(statistics())
            before = record["before"]
            if before is None:
                raise ValueError("missing initial process counters")
            keys = set(before) | set(after)
            if any(after.get(key, 0) < before.get(key, 0) for key in keys):
                raise ValueError("process counters were reset during this batch")
            record["process_delta"] = {
                key: after.get(key, 0) - before.get(key, 0) for key in sorted(keys)
                if after.get(key, 0) != before.get(key, 0)
            }
        except Exception as error:
            self.problem("statistics_after", error)

    def finish(self, state, lifecycle_error=None):
        if self.finished is not None:
            return self.finished
        rows = [row for batch in self.batches if batch["attempts"]
                for row in batch["attempts"][-1]["rows"]]
        elapsed = (self.clock() - self.started) * 1000.0
        measured = sum(stage["sum_ms"] for stage in self.stages.values())
        self.finished = {
            "schema": 1, "job": self.id, "state": state,
            "origin": "background_job_created", "elapsed_ms": elapsed,
            "unattributed_ms": elapsed - measured,
            "unattributed_includes": "event-loop waits and work outside measured slices; not a CPU measurement",
            "display_ready": "not_measured", "worker_overlap": "not_exposed_by_native_api",
            "stages": self.stages, "batches": self.batches,
            "native_candidates": sum(batch["expected"] for batch in self.batches),
            "process_counter_scope": "process activity between batch start and release; may include other clients",
            "reused": sum(row.get("use") == "reused" for row in rows),
            "diagnostics_complete": (not self.errors and not self.omitted_batches
                                     and all(batch["status_complete"] for batch in self.batches)),
            "omitted_batches": self.omitted_batches, "errors": self.errors,
            "lifecycle_error": str(lifecycle_error) if lifecycle_error is not None else None,
        }
        return self.finished

    def emit(self, state, lifecycle_error=None):
        import FreeCAD as App
        try:
            payload = self.finish(state, lifecycle_error)
            App.Console.PrintLog("[HD] exact-report " + json.dumps(
                payload, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n")
        except Exception as error:
            App.Console.PrintLog("[HD] exact-report unavailable: %s\n" % error)
