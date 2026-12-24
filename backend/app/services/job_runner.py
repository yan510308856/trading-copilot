import asyncio
import json
from collections import OrderedDict
from datetime import datetime
from decimal import Decimal

from app import config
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
            o["stage"]: json.loads(o["validated_output_json"]) for o in outputs if o["validated_output_json"]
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


def terminal(job):
    return dict(
        job_id=job["id"],
        final_status=job["status"],
        is_published=bool(job["is_published"]),
        failure_reason=job["failure_reason"],
    )


class Runner:
    def __init__(self):
        self.tasks = set()
        self.events = OrderedDict()
        self.adapter = ModelAdapter()
        self.fetch = provider.fetch
        self.rag = RagConfig()

    def launch(self, jid):
        log = self.events[jid] = []
        self.events.move_to_end(jid)
        if len(self.events) > 64:
            self.events.popitem(last=False)

        async def work():
            with connect(config.DB_PATH) as db:
                await engine.run(
                    db, jid, self.adapter, lambda kind, data: log.append((kind, data)), rag=self.rag
                )

        task = asyncio.create_task(work())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return {"job_id": jid}

    async def stream(self, jid):
        log = self.events.get(jid, [])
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
                yield f"event: terminal\ndata: {dump(terminal(job))}\n\n"
                return
            await asyncio.sleep(0.1)

    async def sweep(self):
        while True:
            with connect(config.DB_PATH) as db:
                clarifications.expire(db)
            await asyncio.sleep(30)
