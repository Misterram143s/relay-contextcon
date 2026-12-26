"""Model access with retries, backoff and a deterministic offline stand-in.

The runtime talks to one interface: `complete(task, state) -> Reply`. Two
implementations exist. GeminiClient calls the Gemini API with exponential
backoff on rate limits and transient failures. OfflineClient is a scripted
policy used by the test suite and by CI, so the whole agent loop is exercised
without a network or a key.
"""
from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass

import httpx

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

SYSTEM = (
    "You are Relay, an autonomous research operator. You work in a loop: you may "
    "call one tool per turn, or hand back a finished brief. Never invent a fact "
    "you did not read from a tool result. Every finding must cite the URL it came "
    "from. Answer with JSON only, matching the schema in the task description."
)


TOOL_ARGS = {
    "type": "object",
    "properties": {
        "url": {"type": "string"},
        "title": {"type": "string"},
        "note": {"type": "string"},
        "source_url": {"type": "string"},
        "query": {"type": "string"},
        "text": {"type": "string"},
        "base_url": {"type": "string"},
    },
    "propertyOrdering": ["url", "title", "note", "source_url", "query", "text", "base_url"],
}

BRIEF = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim": {"type": "string"},
                    "source_url": {"type": "string"},
                    "confidence": {"type": "number"},
                },
                "required": ["claim"],
                "propertyOrdering": ["claim", "source_url", "confidence"],
            },
        },
        "open_questions": {"type": "array", "items": {"type": "string"}},
        "approvals_needed": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "summary"],
    "propertyOrdering": ["title", "summary", "findings", "open_questions", "approvals_needed"],
}

SCHEMAS = {
    "plan": {
        "type": "object",
        "properties": {
            "objective": {"type": "string"},
            "steps": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"title": {"type": "string"}, "tool": {"type": "string"}},
                    "required": ["title"],
                    "propertyOrdering": ["title", "tool"],
                },
            },
        },
        "required": ["objective", "steps"],
        "propertyOrdering": ["objective", "steps"],
    },
    "act": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["tool", "final"]},
            "tool": {"type": "string"},
            "args": TOOL_ARGS,
            "brief": BRIEF,
            "reasoning": {"type": "string"},
        },
        "required": ["action"],
        "propertyOrdering": ["action", "tool", "args", "brief", "reasoning"],
    },
    "validate": {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "critique": {"type": "string"}},
        "required": ["ok"],
        "propertyOrdering": ["ok", "critique"],
    },
}


class LLMError(RuntimeError):
    """The model could not be reached or kept failing."""


class RateLimited(LLMError):
    """The provider asked us to slow down."""


@dataclass
class Reply:
    text: str
    model: str
    latency_ms: int
    attempts: int
    prompt_chars: int


class GeminiClient:
    def __init__(self, api_key: str, model: str, timeout: float = 30.0, max_retries: int = 3) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries

    def complete(self, task: str, state: dict) -> Reply:
        prompt = json.dumps({"task": task, "state": state}, default=str)
        config = {
            "temperature": 0.2,
            "responseMimeType": "application/json",
            "maxOutputTokens": 1600,
        }
        schema = SCHEMAS.get(task)
        if schema is not None:
            config["responseSchema"] = schema
        body = {
            "system_instruction": {"parts": [{"text": SYSTEM}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": config,
        }
        started = time.time()
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    resp = client.post(
                        ENDPOINT.format(model=self.model),
                        headers={"x-goog-api-key": self.api_key, "content-type": "application/json"},
                        json=body,
                    )
                if resp.status_code == 429:
                    raise RateLimited("429 from provider")
                if resp.status_code >= 500:
                    raise LLMError(f"{resp.status_code} from provider")
                if resp.status_code >= 400:
                    raise LLMError(f"{resp.status_code}: {resp.text[:300]}")
                payload = resp.json()
                text = _first_text(payload)
                if not text:
                    raise LLMError("empty completion")
                return Reply(
                    text=text,
                    model=self.model,
                    latency_ms=int((time.time() - started) * 1000),
                    attempts=attempt,
                    prompt_chars=len(prompt),
                )
            except (RateLimited, LLMError, httpx.HTTPError) as exc:
                last_error = exc
                if attempt == self.max_retries:
                    break
                time.sleep(_backoff(attempt, rate_limited=isinstance(exc, RateLimited)))
        raise LLMError(f"model call failed after {self.max_retries} attempts: {last_error}")


def _first_text(payload: dict) -> str:
    candidates = payload.get("candidates") or []
    if not candidates:
        return ""
    parts = candidates[0].get("content", {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts).strip()


def _backoff(attempt: int, rate_limited: bool = False) -> float:
    """Exponential backoff, longer when the provider is telling us to slow down."""
    base = 2.5 if rate_limited else 0.8
    return min(20.0, base * (2 ** (attempt - 1))) + random.uniform(0, 0.5)


class OfflineClient:
    """Deterministic policy that drives the real agent loop without a model.

    It reads the state the runtime hands it, so the plan/tool/final shape is the
    same one Gemini produces. Used by tests and CI.
    """

    model = "offline-policy"

    def complete(self, task: str, state: dict) -> Reply:
        started = time.time()
        if task == "plan":
            payload = {
                "objective": state["goal"],
                "steps": [
                    {"title": "Read the primary source", "tool": "http_get"},
                    {"title": "Extract candidate links", "tool": "extract_links"},
                    {"title": "Remember the findings", "tool": "store_record"},
                ],
            }
        elif task == "act":
            payload = self._act(state)
        elif task == "validate":
            payload = {"ok": True, "critique": ""}
        else:
            payload = {}
        return Reply(
            text=json.dumps(payload),
            model=self.model,
            latency_ms=int((time.time() - started) * 1000),
            attempts=1,
            prompt_chars=len(json.dumps(state, default=str)),
        )

    def _act(self, state: dict) -> dict:
        urls = state.get("seed_urls") or []
        observations = state.get("observations") or []
        fetched = {o.get("args", {}).get("url") for o in observations if o.get("tool") == "http_get"}
        for url in urls:
            if url not in fetched:
                return {
                    "action": "tool",
                    "tool": "http_get",
                    "args": {"url": url},
                    "reasoning": "read the primary source before writing anything",
                }
        stored = [o for o in observations if o.get("tool") == "store_record"]
        if urls and not stored:
            first = next((o for o in observations if o.get("tool") == "http_get" and o.get("ok")), None)
            body = (first or {}).get("data", {}).get("text", "")
            return {
                "action": "tool",
                "tool": "store_record",
                "args": {
                    "title": state["goal"][:120],
                    "note": body[:400] or "no body returned",
                    "source_url": (first or {}).get("args", {}).get("url", ""),
                },
                "reasoning": "write the finding to durable memory",
            }
        findings = []
        for obs in observations:
            if obs.get("tool") == "http_get" and obs.get("ok"):
                text = obs.get("data", {}).get("text", "")
                findings.append(
                    {
                        "claim": (text[:180].replace("\n", " ").strip() or "source returned no readable text"),
                        "source_url": obs.get("args", {}).get("url"),
                        "confidence": 0.6,
                    }
                )
        return {
            "action": "final",
            "brief": {
                "title": state["goal"][:120],
                "summary": "Offline policy read the seed sources and recorded what they said.",
                "findings": findings[:6],
                "open_questions": ["Run with a model key for synthesis beyond the raw source text."],
                "approvals_needed": [],
            },
            "reasoning": "budget spent, hand back what was read",
        }
