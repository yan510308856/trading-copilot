import asyncio
import json
import os
from collections import OrderedDict
from datetime import datetime
from decimal import Decimal
from time import perf_counter

from fastapi import HTTPException

from app import config, telemetry
from app.db.connection import connect, snapshot_read
from app.db.records import dump, rows
from app.domain.swings import swings
from app.harness import engine
from app.harness.llm_adapter import ModelAdapter
from app.market import provider, snapshot
from app.services import clarifications
from app.rag.stage1 import RagConfig


def chart_weeks(evidence, cutoff):
    """仅供图表展示，汇总时以最后一根日线为来源，绝不追加清单项。"""
    weeks = [b for b in evidence["bars"] if b["timeframe"] == "W"]
    if not weeks:
        daily = [
            b | {"high_price": Decimal(b["high_price"]), "low_price": Decimal(b["low_price"])}
            for b in evidence["bars"]
            if b["timeframe"] == "D"
        ]
        weeks = provider.weekly(daily, datetime.fromisoformat(cutoff).astimezone(provider.NY))
        evidence["derived_weeks"] = [
            dict(
                trade_date=b["trade_date"],
                open_price=b["open_price"],
                close_price=b["close_price"],
                high_price=str(b["high_price"]),
                low_price=str(b["low_price"]),
                volume=b["volume"],
                bar_status=b["bar_status"],
            )
            for b in weeks
        ]
    evidence["weekly_swings"] = swings(weeks)


def detail(db, jid):
    clarifications.expire(db)
    with snapshot_read(db):
        job = engine.current(db, jid)
        evidence = snapshot.read(db, job["manifest_id"], mode=job["run_mode"])
        chart_weeks(evidence, job["cutoff_ts"])
        outputs = rows(db, "SELECT * FROM review_stage_outputs WHERE job_id=? ORDER BY rowid", (jid,))
        stages = {
            o["stage"]: json.loads(o["validated_output_json"])
            for o in outputs
            if o["validated_output_json"]
        }
        return dict(
            job=job,
            evidence=evidence,
            outputs=outputs,
            stages=stages,
            tools=rows(db, "SELECT * FROM tool_invocations WHERE job_id=? ORDER BY rowid", (jid,)),
            clarifications=rows(
                db, "SELECT * FROM review_clarifications WHERE job_id=? ORDER BY rowid", (jid,)
            ),
            calls=rows(db, "SELECT * FROM llm_calls WHERE job_id=? ORDER BY rowid", (jid,)),
        )


class Runner:
    def __init__(self, max_concurrent=None, max_queue=None):
        if max_concurrent is None:
            max_concurrent = int(os.getenv("COPILOT_MAX_CONCURRENT_REVIEWS", "4"))
        if max_queue is None:
            max_queue = int(os.getenv("COPILOT_MAX_QUEUED_REVIEWS", "16"))
        if max_concurrent < 1 or max_queue < 0:
            raise ValueError("审查并发数必须为正，排队上限不能为负")
        self.capacity = max_concurrent + max_queue
        # Bound blocking market fetches independently so admitted jobs can still
        # get their ID and be cancelled while all review workers are occupied.
        self.preparations = asyncio.Semaphore(max_concurrent)
        self.slots = asyncio.Semaphore(max_concurrent)
        self.tasks = {}  # Task → job ID, or None during preparation
        self.waiting = {}
        self.events = OrderedDict()
        self.adapter = ModelAdapter()
        self.fetch = provider.fetch
        self.rag = RagConfig()

    def _admit(self):
        if len(self.tasks) >= self.capacity:
            telemetry.record("overload", status_code=429, capacity=self.capacity)
            raise HTTPException(429, "审查队列已满，请稍后重试")

    def _finished(self, task):
        self.tasks.pop(task, None)
        # Retrieve errors even after a disconnect. asyncio's default "never
        # retrieved" traceback may contain request data.
        if not task.cancelled():
            task.exception()

    def _track(self, coroutine, jid=None):
        task = asyncio.create_task(coroutine)
        self.tasks[task] = jid
        task.add_done_callback(self._finished)
        return task

    async def submit(self, prepare, *args, **kwargs):
        # Count prefetches before any await or DB mutation. A disconnected HTTP client
        # must not orphan a job that commits in the worker thread.
        self._admit()
        admitted_at = perf_counter()

        async def prepare_and_launch():
            try:
                async with self.preparations:
                    telemetry.record("preparing", prepare_wait_ms=telemetry.elapsed(admitted_at))
                    jid = await asyncio.to_thread(prepare, *args, **kwargs)
            finally:
                self.tasks.pop(asyncio.current_task(), None)
            return self.launch(jid)

        with telemetry.bind(trace_id=telemetry.trace_id()):
            return await asyncio.shield(self._track(prepare_and_launch()))

    def trace_for(self, jid):
        return self.events[jid][0] if jid in self.events else None

    def launch(self, jid):
        self._admit()
        tid = telemetry.trace_id()
        log = []
        self.events[jid] = (tid, log)
        self.events.move_to_end(jid)
        # A long-running review must survive a burst of short ones.
        if len(self.events) > max(64, self.capacity):
            active = set(self.tasks.values())
            oldest = next(key for key in self.events if key not in active)
            del self.events[oldest]
        queued_at = perf_counter()

        def emit(kind, data):
            log.append((kind, data | {"trace_id": tid}))

        async def work():
            with telemetry.bind(trace_id=tid, job_id=jid):
                async with self.slots:
                    self.waiting.pop(jid, None)
                    telemetry.record("dequeued", queue_wait_ms=telemetry.elapsed(queued_at))
                    with telemetry.timed("review") as stats, connect(config.DB_PATH) as db:
                        job = engine.current(db, jid)
                        if job["status"] in ("queued", "stage2"):
                            job = await engine.run(db, jid, self.adapter, emit, rag=self.rag)
                        stats.update(status=job["status"], repair_count=job["repair_retries_used"])

        self.waiting[jid] = (self._track(work(), jid), queued_at)
        with telemetry.bind(trace_id=tid, job_id=jid):
            telemetry.record("queued")
        return {"job_id": jid}

    def cancel_waiting(self, jid):
        pending = self.waiting.pop(jid, None)
        if pending:
            task, start = pending
            task.cancel()
            self.tasks.pop(task, None)
            telemetry.record("queue_cancelled", job_id=jid, queue_wait_ms=telemetry.elapsed(start))

    async def stream(self, jid):
        tid, log = self.events.get(jid, (telemetry.trace_id(), []))
        cursor = 0
        while True:
            while cursor < len(log):
                kind, data = log[cursor]
                cursor += 1
                yield f"event: {kind}\ndata: {dump(data)}\n\n"
                if kind == "terminal":
                    return
            with connect(config.DB_PATH) as db:
                job = engine.current(db, jid)
            if job["status"] == "awaiting_clarification":
                return
            if job["status"] not in ("queued", "stage1", "stage2"):
                payload = engine.terminal_event(job) | {"trace_id": tid}
                yield f"event: terminal\ndata: {dump(payload)}\n\n"
                return
            await asyncio.sleep(0.1)

    async def sweep(self):
        while True:
            with connect(config.DB_PATH) as db:
                clarifications.expire(db)
            await asyncio.sleep(30)
