from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import config
from app.api import responses as res
from app.api.routes.data import run
from app.db.connection import connect
from app.db.repositories import jobs
from app.domain.risk import PlanVersion, StrictModel
from app.domain.schemas import (
    CombinedOutput,
    Stage1Output,
    Stage2AOutput,
    Stage2BOutput,
)
from app.harness.engine import current
from app.services import clarifications, job_runner, profile_service


def guard_demo(request: Request):
    if request.method == "POST" and getattr(request.app.state, "offline_demo", False):
        raise HTTPException(403, "离线演示仅使用已保存的审查和画像，不请求外部服务。")


router = APIRouter(prefix="/api", dependencies=[Depends(guard_demo)])


OVERLOAD = {429: {"description": "审查队列已满，请稍后重试"}}


class Start(StrictModel):
    model_provider: Literal["openai", "deepseek"] = "deepseek"
    strategy_mode: res.StrategyMode = "fixed"


class Answer(StrictModel):
    clarification_id: str
    answer_text: str = Field(min_length=1)
    modifies_plan: bool
    plan_version: PlanVersion | None = None


class Stages(BaseModel):
    stage1: Stage1Output | None = None
    stage2a: Stage2AOutput | None = None
    stage2a_clarified: Stage2AOutput | None = None
    stage2b: Stage2BOutput | None = None
    stage2_combined: CombinedOutput | None = None


class Snapshot(BaseModel):
    job: res.Job
    evidence: res.Evidence
    outputs: list[res.OutputRow]
    stages: Stages
    tools: list[res.Tool]
    clarifications: list[res.Clarification]
    calls: list[res.Call]


@router.post(
    "/plans/{plan_id}/reviews",
    status_code=202,
    response_model=res.Started,
    responses=OVERLOAD,
    response_model_exclude_unset=True,
)
async def start(plan_id: str, request: Request, body: Start | None = None):
    body = body or Start()
    runner = request.app.state.runner
    try:
        return await runner.submit(
            run,
            jobs.prepare_live,
            plan_id,
            runner.fetch,
            provider=body.model_provider,
            strategy=body.strategy_mode,
        )
    except (httpx.HTTPError, KeyError, IndexError, TypeError) as exc:
        raise HTTPException(502, "行情预拉取失败") from exc


@router.get("/reviews/{job_id}", response_model=Snapshot, response_model_exclude_unset=True)
def detail(job_id: str):
    return run(job_runner.detail, job_id)


@router.get("/reviews/{job_id}/stream")
async def stream(job_id: str, request: Request):
    run(current, job_id)
    return StreamingResponse(
        request.app.state.runner.stream(job_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/reviews/{job_id}/cancel", response_model=res.Job, response_model_exclude_unset=True)
async def cancel(job_id: str, request: Request):
    job = run(clarifications.cancel, job_id)
    request.app.state.runner.cancel_waiting(job_id)
    return job


@router.post(
    "/reviews/{job_id}/clarify",
    status_code=202,
    response_model=res.Started,
    responses=OVERLOAD,
    response_model_exclude_unset=True,
)
async def clarify(job_id: str, body: Answer, request: Request):
    runner = request.app.state.runner
    try:
        return await runner.submit(run, clarifications.answer, job_id, body, runner.fetch)
    except (httpx.HTTPError, KeyError, IndexError, TypeError) as exc:
        raise HTTPException(502, "行情预拉取失败") from exc


@router.post("/profiles/draft", response_model=res.Drafted, response_model_exclude_unset=True)
async def profile(body: profile_service.Draft, request: Request):
    with connect(config.DB_PATH) as db:
        try:
            pid = await profile_service.generate(db, request.app.state.runner.adapter, body)
        except (httpx.HTTPError, TimeoutError, KeyError, IndexError) as exc:
            raise HTTPException(502, "画像生成失败") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"profile_version_id": pid}
