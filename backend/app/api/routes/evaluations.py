import json
import re
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict

from app import config
from app.db.connection import connect, snapshot_read
from app.db.records import rows
from app.services.evaluations import archived_items, items

router = APIRouter(prefix="/api/evals/runs")


class Trigger(BaseModel):
    experiment_type: Literal["model", "strategy", "retrieval", "sycophancy", "profile"]
    split: Literal["dev", "final"]


class Summary(BaseModel):
    groups: dict[str, dict[str, object]]
    paired: dict[str, str | float]
    completed_items: int
    planned: int
    cost_micro_usd: int
    remaining_micro_usd: int


class Run(Trigger):
    id: str
    started_at: str
    finished_at: str | None
    status: str
    metrics: Summary | None
    matched_from: str | None


class Item(BaseModel):
    model_config = ConfigDict(extra="allow")
    eval_case_id: str
    variant_label: str
    repeat_idx: int
    symbol: str
    cutoff_ts: str
    outcome_bucket: str
    latency_ms: int
    cost_micro_usd: int
    wrong: bool
    first: list[str] | None = None
    raw: list[str] | None = None
    shown: list[str] | None = None
    expected: dict | None = None
    facts: dict[str, list] | None = None
    signal: dict[str, str] | None = None
    reason: str | None = None
    refs: list[str] = []
    errors: list[str] = []
    hits: int
    cites: int
    tokens_in: int = 0
    tokens_out: int = 0


class EvalDetail(Run):
    items: list[Item]
    config: dict


def fetch(rid=None, *, details=True):
    path = config.ROOT / "data/m4.sqlite3"
    if config.DB_PATH.is_file():
        with connect(config.DB_PATH) as current:
            if current.execute("SELECT 1 FROM eval_runs LIMIT 1").fetchone():
                path = config.DB_PATH
    if not path.is_file():
        if rid is None:
            return []
        raise HTTPException(404, "尚无评测记录")
    with connect(path) as db, snapshot_read(db):
        data = rows(
            db, "SELECT * FROM eval_runs WHERE (? IS NULL OR id=?) ORDER BY started_at DESC", (rid, rid)
        )
        for r in data:
            r["matched_from"] = json.loads(r["config_json"]).get("matched_from")
            r["metrics"] = json.loads(r["summary_metrics_json"] or "null")
        if rid is None:
            return data
        if not data:
            raise HTTPException(404, "运行不存在")
        record = data[0]
        if not details:
            return record
        cfg = json.loads(record["config_json"])
        if cfg.get("offline_archive"):
            path = config.ROOT / "evals/reports" / (rid + ".md")
            if not path.is_file():
                raise HTTPException(404, "归档明细缺失")
            entries = archived_items(path)
        else:
            entries = items(db, rid)
        return record | dict(items=entries, config=cfg)


@router.get("", response_model=list[Run])
def history():
    return fetch()


@router.post("", status_code=403)
def trigger(body: Trigger):
    raise HTTPException(
        403,
        f"只读工作台，请在本机执行 python -m evals.runner --exp {body.experiment_type} --split {body.split}",
    )


@router.get("/{run_id}", response_model=EvalDetail)
def detail(run_id: str):
    return fetch(run_id)


@router.get(
    "/{run_id}/report/{kind}",
    response_class=FileResponse,
    responses={
        200: {
            "content": {
                "text/html": {"schema": {"type": "string"}},
                "text/markdown": {"schema": {"type": "string"}},
            }
        }
    },
)
def report(run_id: str, kind: Literal["html", "md"], download: bool = False):
    r = fetch(run_id, details=False)
    name = run_id + "." + kind
    path = config.ROOT / "evals/reports" / name
    if r["report_" + kind + "_path"] != name or not path.is_file():
        raise HTTPException(404, "报告未就绪")
    return serve(path, kind, download)


@router.get(
    "/archive/{name}",
    response_class=FileResponse,
    responses={200: {"content": {"text/html": {"schema": {"type": "string"}}}}},
)
def archive(name: str):
    # Preserve relative links inside the frozen comparison without exposing a directory.
    if name == "retest.html":
        path = config.ROOT / "evals/reports/retest.html"
        if path.is_file():
            return serve(path, "html", False)
    if re.fullmatch(r"m4_[0-9TZ:._a-f-]+\.html", name):
        return report(name[:-5], "html")
    raise HTTPException(404, "报告不存在")


def serve(path, kind, download):
    return FileResponse(
        path,
        media_type="text/html" if kind == "html" else "text/markdown",
        filename=path.name,
        content_disposition_type="attachment" if download else "inline",
        headers={"Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'"},
    )
