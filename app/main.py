"""HTTP surface: start a run, watch its trace, decide on an approval."""
from __future__ import annotations

import os
import threading
import time

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .agent import Relay
from .config import load_settings
from .db import Store
from .llm import GeminiClient, OfflineClient
from .meko import MekoError, MekoMemory
from .ui import INDEX_HTML

settings = load_settings()
store = Store(settings.db_path)
client = (
    GeminiClient(settings.gemini_api_key, settings.gemini_model, settings.llm_timeout, settings.llm_max_retries)
    if settings.llm_ready
    else OfflineClient()
)
relay = Relay(settings, store, client)
meko = MekoMemory(
    api_key=settings.meko_api_key,
    mcp_url=settings.meko_mcp_url,
    datapack_id=settings.meko_datapack_id,
)
app = FastAPI(title="Relay", version="1.0.0", description="Autonomous research-ops agent")


class RunRequest(BaseModel):
    goal: str = Field(min_length=8, max_length=600)
    seed_urls: list[str] = Field(default_factory=list, max_length=5)


class ApprovalRequest(BaseModel):
    approval_id: str
    approved: bool


def _execute(run_id: str, goal: str, seed_urls: list[str]) -> None:
    try:
        relay.run(run_id, goal, seed_urls)
    except Exception as exc:  # a crash must land on the run, not on the server
        store.set_status(run_id, "failed", None, f"{type(exc).__name__}: {exc}")
        store.add_step(run_id, 999, "runtime", "run.failed", {"error": str(exc)})


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return INDEX_HTML


class MemoryWrite(BaseModel):
    text: str = Field(min_length=8, max_length=2000)
    agent: str = Field(default="relay:app", max_length=80)


class MemoryQuery(BaseModel):
    query: str = Field(min_length=3, max_length=400)
    agent: str = Field(default="relay:app", max_length=80)


@app.get("/api/meko/recent")
def meko_recent() -> dict:
    if not meko.available:
        return {"configured": False, "items": []}
    try:
        items = meko.recent(8)
    except MekoError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"configured": True, "items": items, "count": len(items)}


@app.get("/api/meko/status")
def meko_status() -> dict:
    return {"configured": meko.available, "datapack_id": settings.meko_datapack_id}


@app.post("/api/meko/remember")
def meko_remember(body: MemoryWrite) -> dict:
    if not meko.available:
        raise HTTPException(503, "Meko is not configured on this deployment")
    try:
        memory_id = meko.remember(body.text, body.agent)
    except MekoError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"stored": bool(memory_id), "memory_id": memory_id, "agent": body.agent}


@app.post("/api/meko/recall")
def meko_recall(body: MemoryQuery) -> dict:
    if not meko.available:
        raise HTTPException(503, "Meko is not configured on this deployment")
    try:
        hits = meko.recall(body.query, body.agent)
    except MekoError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"agent": body.agent, "hits": hits, "count": len(hits)}


@app.get("/healthz")
def healthz() -> dict:
    return {
        "ok": True,
        "model": client.model,
        "offline": not settings.llm_ready,
        "max_steps": settings.max_steps,
        "max_fetches": settings.max_fetches,
        "memory_records": store.memory_count(),
    }


@app.post("/api/runs")
def create_run(request: RunRequest) -> dict:
    run_id = store.create_run(request.goal)
    if os.getenv("RELAY_SYNC") == "1":
        # Serverless platforms freeze a function once it responds, so the run has
        # to finish inside the request there instead of on a background thread.
        _execute(run_id, request.goal, request.seed_urls)
        return {"run_id": run_id, "status": (store.get_run(run_id) or {}).get("status", "unknown")}
    thread = threading.Thread(target=_execute, args=(run_id, request.goal, request.seed_urls), daemon=True)
    thread.start()
    return {"run_id": run_id, "status": "queued"}


@app.get("/api/runs")
def list_runs() -> dict:
    return {"runs": store.list_runs()}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return {"run": run, "steps": store.get_steps(run_id), "approvals": store.pending_approvals(run_id)}


@app.post("/api/runs/{run_id}/approve")
def approve(run_id: str, request: ApprovalRequest) -> dict:
    try:
        return relay.resume_after_approval(run_id, request.approval_id, request.approved)
    except KeyError:
        raise HTTPException(status_code=404, detail="approval not found")
