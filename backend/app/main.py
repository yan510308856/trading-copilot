import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import config
from app.api.routes.data import router
from app.api.routes.evaluations import router as evaluations
from app.api.routes.reviews import router as reviews
from app.db.connection import connect, migrate
from app.harness.budget import recover
from app.services.job_runner import Runner
from app.telemetry import TraceMiddleware


@asynccontextmanager
async def lifespan(app: FastAPI):
    migrate(config.DB_PATH)
    with connect(config.DB_PATH) as db:
        recover(db)
        app.state.offline_demo = bool(
            db.execute(
                "SELECT 1 FROM eval_runs WHERE json_extract(config_json,'$.offline_archive')=1 LIMIT 1"
            ).fetchone()
        )
    runner = app.state.runner = Runner()
    sweep = asyncio.create_task(runner.sweep())
    try:
        yield
    finally:
        app.state.offline_demo = False
        sweep.cancel()
        for task in runner.tasks:
            task.cancel()
        await asyncio.gather(sweep, *runner.tasks, return_exceptions=True)


app = FastAPI(title="Trading Discipline Copilot", version="0.0.1", lifespan=lifespan)
app.include_router(router)
app.include_router(reviews)
app.include_router(evaluations)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    expose_headers=["X-Trace-ID"],
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Content-Type"],
)

app.add_middleware(TraceMiddleware)


@app.get("/api/health")
def health():
    return {"status": "ok"}
