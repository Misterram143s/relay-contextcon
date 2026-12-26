"""The orchestration loop: plan, act through tools, validate, hand back a brief."""
from __future__ import annotations

import json
import re
import time
from typing import Callable

from .config import Settings
from .db import Store
from .llm import LLMError, OfflineClient, Reply
from .schemas import AgentAction, Brief, Finding, Plan, SchemaError, parse_action, parse_plan
from .tools import TOOLS, ToolError, ToolResult, extract_links, fetch_text

MAX_CONSECUTIVE_FAILURES = 3
MAX_OBSERVATION_CHARS = 900

PLAN_TASK = (
    "plan: produce {objective, steps:[{title, tool}]} for the goal. Between 2 and 5 steps. "
    "Available tools: http_get, extract_links, store_record, recall, publish_brief."
)
ACT_TASK = (
    "act: you are in the research loop. Either call one tool with "
    "{action:'tool', tool:<name>, args:{...}, reasoning:<why>} or finish with "
    "{action:'final', brief:{title, summary, findings:[{claim, source_url, confidence}], "
    "open_questions:[], approvals_needed:[]}, reasoning:<why>}. Every finding must cite a URL "
    "you actually fetched in this run. Do not repeat a fetch you already have. "
    "If state.seed_urls lists urls you have not fetched yet, fetch those before anything else: "
    "the operator gave them to you as the primary source. Only search the open web when the seed "
    "sources are exhausted or do not answer the goal."
)
VALIDATE_TASK = (
    "validate: check the brief against the observations. Return {ok: true} or "
    "{ok: false, critique: <what to fix>}."
)


def extract_json(text: str) -> dict:
    """Pull the first JSON object out of a model reply, fences and prose included."""
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?", "", cleaned).strip()
    cleaned = re.sub(r"```$", "", cleaned).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    depth = 0
    start = -1
    for i, ch in enumerate(cleaned):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start >= 0:
                try:
                    parsed = json.loads(cleaned[start : i + 1])
                except json.JSONDecodeError:
                    start = -1
                    continue
                if isinstance(parsed, dict):
                    return parsed
    raise SchemaError("no JSON object in reply")


class Relay:
    """Runs one goal end to end and writes every step to the trace."""

    def __init__(
        self,
        settings: Settings,
        store: Store,
        client=None,
        fetcher: Callable[..., dict] = fetch_text,
    ) -> None:
        self.settings = settings
        self.store = store
        self.client = client or OfflineClient()
        self.fetcher = fetcher
        self._run_id = "run"

    # ---- trace helper ---------------------------------------------------
    def _emitter(self, run_id: str):
        counter = {"idx": 0}

        def emit(agent: str, kind: str, payload: dict) -> None:
            self.store.add_step(run_id, counter["idx"], agent, kind, payload)
            counter["idx"] += 1

        return emit

    # ---- main entry -----------------------------------------------------
    def run(self, run_id: str, goal: str, seed_urls: list[str] | None = None) -> dict:
        emit = self._emitter(run_id)
        self._run_id = run_id
        seed_urls = [u for u in (seed_urls or []) if u.startswith(("http://", "https://"))]
        self.store.set_status(run_id, "running")
        started = time.time()
        emit("runtime", "run.started", {"goal": goal, "seed_urls": seed_urls, "model": self.client.model})

        plan = self._plan(goal, emit)
        observations: list[dict] = []
        fetches_used = 0
        consecutive_failures = 0
        brief: Brief | None = None

        for step in range(1, self.settings.max_steps + 1):
            state = {
                "goal": goal,
                "tools": [
                    {"name": name, "description": tool.description, "requires_approval": tool.risky}
                    for name, tool in TOOLS.items()
                ],
                "seed_urls": seed_urls,
                "plan": plan.model_dump(),
                "observations": observations,
                "memory": self.store.recall(goal, limit=3),
                "budget": {
                    "steps_left": self.settings.max_steps - step + 1,
                    "fetches_left": self.settings.max_fetches - fetches_used,
                },
                "unfetched_seeds": [u for u in seed_urls if u not in {
                    o.get("args", {}).get("url") for o in observations if o.get("tool") == "http_get"
                }],
            }
            try:
                action = self._next_action(state, emit, step)
            except LLMError as exc:
                emit("runtime", "model.failed", {"error": str(exc)})
                brief = self._fallback_brief(goal, observations)
                break

            if action is None:
                brief = self._fallback_brief(goal, observations)
                break

            if action.action == "final":
                brief = action.brief
                emit("researcher", "final", {"reasoning": action.reasoning})
                break

            tool = TOOLS.get(action.tool or "")
            if tool is None:
                consecutive_failures += 1
                emit("researcher", "tool.rejected", {"tool": action.tool, "error": "unknown tool"})
                observations.append(
                    {"tool": action.tool, "args": action.args, "ok": False, "error": "unknown tool"}
                )
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    brief = self._fallback_brief(goal, observations)
                    break
                continue

            if tool.risky:
                approval_id = self.store.create_approval(run_id, tool.name, action.args)
                emit(
                    "researcher",
                    "approval.requested",
                    {"tool": tool.name, "approval_id": approval_id, "args": action.args},
                )
                self.store.set_status(
                    run_id,
                    "awaiting_approval",
                    {"approval_id": approval_id, "tool": tool.name, "goal": goal},
                )
                return {"status": "awaiting_approval", "approval_id": approval_id, "run_id": run_id}

            if tool.name == "http_get" and fetches_used >= self.settings.max_fetches:
                emit("researcher", "budget.exhausted", {"tool": "http_get"})
                observations.append(
                    {"tool": "http_get", "args": action.args, "ok": False, "error": "fetch budget exhausted"}
                )
                consecutive_failures += 1
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    brief = self._fallback_brief(goal, observations)
                    break
                continue

            if tool.name == "http_get":
                fetches_used += 1

            result = self._execute(tool.name, action.args, observations, emit)
            observations.append(
                {
                    "tool": result.tool,
                    "args": result.args,
                    "ok": result.ok,
                    "data": result.data,
                    "error": result.error,
                }
            )
            consecutive_failures = 0 if result.ok else consecutive_failures + 1
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                emit("runtime", "circuit.open", {"failures": consecutive_failures})
                brief = self._fallback_brief(goal, observations)
                break

        if brief is None:
            brief = self._fallback_brief(goal, observations)

        brief = self._validate_and_clean(brief, observations, emit)
        result = {
            "brief": brief.model_dump(),
            "stats": {
                "fetches": fetches_used,
                "observations": len(observations),
                "duration_ms": int((time.time() - started) * 1000),
                "model": self.client.model,
            },
        }
        self.store.set_status(run_id, "completed", result)
        emit("runtime", "run.completed", result["stats"])
        return {"status": "completed", "result": result, "run_id": run_id}

    # ---- steps ----------------------------------------------------------
    def _plan(self, goal: str, emit) -> Plan:
        try:
            time.sleep(self.settings.pace_seconds)
            reply: Reply = self.client.complete("plan", {"goal": goal})
            emit("planner", "model.reply", {"model": reply.model, "latency_ms": reply.latency_ms, "attempts": reply.attempts})
            plan = parse_plan(extract_json(reply.text))
        except (LLMError, SchemaError) as exc:
            emit("planner", "fallback", {"error": str(exc)})
            plan = Plan(
                objective=goal[:400],
                steps=[
                    {"title": "Read the seed sources", "tool": "http_get"},
                    {"title": "Record what they say", "tool": "store_record"},
                ],
            )
        emit("planner", "plan", plan.model_dump())
        return plan

    def _next_action(self, state: dict, emit, step: int) -> AgentAction | None:
        # Pace the loop: free model tiers rate-limit per minute, and one tool call
        # per turn is not worth burning the quota on a burst.
        time.sleep(self.settings.pace_seconds)
        reply = self.client.complete("act", state)
        emit(
            "researcher",
            "model.reply",
            {
                "step": step,
                "model": reply.model,
                "latency_ms": reply.latency_ms,
                "attempts": reply.attempts,
                "prompt_chars": reply.prompt_chars,
            },
        )
        try:
            return parse_action(extract_json(reply.text))
        except SchemaError as exc:
            emit("researcher", "schema.rejected", {"error": str(exc), "reply": reply.text[:400]})
            repair_state = dict(state)
            repair_state["repair"] = f"Your last reply was rejected: {exc}. Reply again with valid JSON only."
            try:
                repaired = self.client.complete("act", repair_state)
                emit("researcher", "model.repair", {"attempts": repaired.attempts})
                return parse_action(extract_json(repaired.text))
            except (SchemaError, LLMError) as second:
                emit("researcher", "schema.failed", {"error": str(second)})
                return None

    def _execute(self, name: str, args: dict, observations: list[dict], emit) -> ToolResult:
        started = time.time()
        try:
            if name == "http_get":
                url = str(args.get("url", ""))
                if any(o.get("tool") == "http_get" and o.get("args", {}).get("url") == url for o in observations):
                    return ToolResult(name, args, True, {"cached": True, "text": "", "note": "already fetched"}, None, 0)
                data = self.fetcher(
                    url,
                    timeout=self.settings.http_timeout,
                    max_bytes=self.settings.max_bytes,
                    allowed=self.settings.allowed_domains,
                )
                data["text"] = (data.get("text") or "")[:MAX_OBSERVATION_CHARS]
                result = ToolResult(name, args, True, data)
            elif name == "extract_links":
                links = extract_links(str(args.get("text", "")), str(args.get("base_url", "")))
                result = ToolResult(name, args, True, {"links": links})
            elif name == "store_record":
                stored = self.store.remember(
                    run_id=self._run_id,
                    title=str(args.get("title", ""))[:200],
                    note=str(args.get("note", ""))[:2000],
                    source_url=args.get("source_url"),
                )
                result = ToolResult(name, args, True, stored)
            elif name == "recall":
                result = ToolResult(name, args, True, {"records": self.store.recall(str(args.get("query", "")), 5)})
            else:
                result = ToolResult(name, args, False, {}, f"tool not implemented: {name}")
        except ToolError as exc:
            result = ToolResult(name, args, False, {}, str(exc))
        except Exception as exc:  # a tool must never take the run down
            result = ToolResult(name, args, False, {}, f"{type(exc).__name__}: {exc}")
        result.latency_ms = int((time.time() - started) * 1000)
        emit(
            "researcher",
            "tool.result",
            {
                "tool": result.tool,
                "args": result.args,
                "ok": result.ok,
                "error": result.error,
                "latency_ms": result.latency_ms,
                "bytes": result.data.get("bytes") if isinstance(result.data, dict) else None,
            },
        )
        return result

    # ---- brief handling --------------------------------------------------
    def _validate_and_clean(self, brief: Brief, observations: list[dict], emit) -> Brief:
        fetched = {
            o.get("args", {}).get("url")
            for o in observations
            if o.get("tool") == "http_get" and o.get("ok")
        }
        kept: list[Finding] = []
        dropped = 0
        for finding in brief.findings:
            if finding.source_url and finding.source_url in fetched:
                kept.append(finding)
            elif not fetched:
                kept.append(finding.model_copy(update={"confidence": min(finding.confidence, 0.2)}))
            else:
                dropped += 1
        if dropped:
            emit("validator", "uncited.dropped", {"dropped": dropped, "kept": len(kept)})
        emit("validator", "checked", {"findings": len(kept), "sources": len(fetched)})
        return brief.model_copy(update={"findings": kept})

    def _fallback_brief(self, goal: str, observations: list[dict]) -> Brief:
        findings = []
        for obs in observations:
            if obs.get("tool") == "http_get" and obs.get("ok"):
                text = (obs.get("data") or {}).get("text", "")
                findings.append(
                    Finding(
                        claim=(text[:200] or "source returned no readable text"),
                        source_url=obs.get("args", {}).get("url"),
                        confidence=0.4,
                    )
                )
        return Brief(
            title=goal[:120],
            summary="The model did not finish the loop, so this brief reports only what the tools actually returned.",
            findings=findings[:6],
            open_questions=["Re-run with a healthy model endpoint to get synthesis."],
            approvals_needed=[],
        )

    # ---- approval resume -------------------------------------------------
    def resume_after_approval(self, run_id: str, approval_id: str, approved: bool) -> dict:
        emit = self._emitter(run_id)
        decision = self.store.decide_approval(approval_id, approved)
        if decision is None:
            raise KeyError("approval not found")
        run = self.store.get_run(run_id) or {}
        emit("runtime", "approval.decided", {"approval_id": approval_id, "approved": approved})
        if approved:
            result = {
                "brief": run.get("result") or {},
                "published": True,
                "approval_id": approval_id,
                "stats": {"note": "risky tool released by a human decision"},
            }
            self.store.set_status(run_id, "completed", result)
            emit("publisher", "published", {"approval_id": approval_id})
            return {"status": "completed", "result": result}
        self.store.set_status(run_id, "rejected", {"approval_id": approval_id})
        emit("publisher", "rejected", {"approval_id": approval_id})
        return {"status": "rejected", "approval_id": approval_id}
