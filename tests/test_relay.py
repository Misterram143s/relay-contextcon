"""The agent loop, the guards around it, and the contracts it depends on."""
from __future__ import annotations

import json

import pytest

from app.agent import Relay, extract_json
from app.config import Settings
from app.db import Store
from app.llm import GeminiClient, LLMError, OfflineClient, Reply
from app.schemas import SchemaError, parse_action
from app.tools import ToolError, fetch_text

PAGE = "Relay read the page. The deadline is 31 December 2026. Entry is free."


def fake_fetcher(url, *, timeout, max_bytes, allowed):
    return {
        "status": 200,
        "content_type": "text/html",
        "bytes": len(PAGE),
        "truncated": False,
        "text": PAGE,
        "final_url": url,
    }


def make_settings(**overrides) -> Settings:
    base = dict(max_steps=6, max_fetches=3, db_path=":memory:", pace_seconds=0.0)
    base.update(overrides)
    return Settings(**base)


@pytest.fixture()
def store(tmp_path):
    return Store(str(tmp_path / "relay.db"))


class StubbornClient:
    """Always asks for another fetch, to exercise the budget and the breaker."""

    model = "stubborn"

    def complete(self, task: str, state: dict) -> Reply:
        if task == "plan":
            payload = {"objective": state["goal"], "steps": [{"title": "keep fetching", "tool": "http_get"}]}
        else:
            n = len(state["observations"])
            payload = {"action": "tool", "tool": "http_get", "args": {"url": f"https://example.com/{n}"}}
        return Reply(json.dumps(payload), "stubborn", 1, 1, 10)


def test_offline_run_completes_with_cited_findings(store):
    relay = Relay(make_settings(), store, OfflineClient(), fake_fetcher)
    goal = "Find the deadline for the Zyrelyx hackathon"
    run_id = store.create_run(goal)
    result = relay.run(run_id, goal, ["https://example.com/a"])
    assert result["status"] == "completed"
    run = store.get_run(run_id)
    assert run["status"] == "completed"
    findings = run["result"]["brief"]["findings"]
    assert findings, "a completed run must report what it read"
    assert findings[0]["source_url"] == "https://example.com/a"
    kinds = [step["kind"] for step in store.get_steps(run_id)]
    assert "plan" in kinds and "tool.result" in kinds and "run.completed" in kinds


def test_memory_deduplicates_identical_records(store):
    first = store.remember("run_1", "Deadline", "31 December 2026", "https://example.com/a")
    second = store.remember("run_2", "Deadline", "31 December 2026", "https://example.com/a")
    assert first["stored"] is True
    assert second["stored"] is False and second["reason"] == "duplicate"
    assert store.memory_count() == 1


def test_fetch_budget_is_enforced(store):
    relay = Relay(make_settings(max_fetches=1, max_steps=6), store, StubbornClient(), fake_fetcher)
    run_id = store.create_run("Fetch more pages than the budget allows")
    result = relay.run(run_id, "Fetch more pages than the budget allows", ["https://example.com/a"])
    assert result["status"] == "completed"
    run = store.get_run(run_id)
    assert run["result"]["stats"]["fetches"] == 1


def test_private_hosts_are_refused():
    for url in ("http://127.0.0.1/", "http://localhost:8000/", "http://169.254.169.254/latest/meta-data/"):
        with pytest.raises(ToolError):
            fetch_text(url, timeout=1, max_bytes=100, allowed=())
    with pytest.raises(ToolError):
        fetch_text("file:///etc/passwd", timeout=1, max_bytes=100, allowed=())


def test_allowlist_blocks_other_domains():
    with pytest.raises(ToolError):
        fetch_text("https://evil.example.com/", timeout=1, max_bytes=100, allowed=("good.example.com",))


def test_extract_json_handles_fences_and_prose():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Sure, here you go: {"action": "final", "brief": null} thanks')["action"] == "final"
    with pytest.raises(SchemaError):
        extract_json("no json here at all")


def test_parse_action_rejects_unknown_shape():
    with pytest.raises(SchemaError):
        parse_action({"action": "teleport"})
    with pytest.raises(SchemaError):
        parse_action({"action": "tool", "tool": "http_get", "args": {"url": object()}})


def test_client_retries_then_fails(monkeypatch):
    class Resp:
        status_code = 429
        text = "slow down"

        def json(self):
            return {}

    class Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            return Resp()

    monkeypatch.setattr("app.llm.httpx.Client", Client)
    monkeypatch.setattr("app.llm.time.sleep", lambda *_: None)
    client = GeminiClient("key", "gemini-2.5-flash", max_retries=3)
    with pytest.raises(LLMError):
        client.complete("act", {"goal": "x"})


def test_client_recovers_after_a_rate_limit(monkeypatch):
    calls = {"n": 0}

    class Resp:
        def __init__(self, code):
            self.status_code = code
            self.text = ""

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}

    class Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            calls["n"] += 1
            return Resp(429 if calls["n"] == 1 else 200)

    monkeypatch.setattr("app.llm.httpx.Client", Client)
    monkeypatch.setattr("app.llm.time.sleep", lambda *_: None)
    reply = GeminiClient("key", "gemini-2.5-flash", max_retries=3).complete("act", {"goal": "x"})
    assert reply.attempts == 2 and reply.text == '{"ok": true}'


def test_risky_tool_pauses_for_a_human(store):
    class Publisher:
        model = "publisher"

        def complete(self, task: str, state: dict) -> Reply:
            if task == "plan":
                payload = {"objective": state["goal"], "steps": [{"title": "publish"}]}
            else:
                payload = {"action": "tool", "tool": "publish_brief", "args": {"brief": {"title": "t"}}}
            return Reply(json.dumps(payload), "publisher", 1, 1, 10)

    relay = Relay(make_settings(), store, Publisher(), fake_fetcher)
    run_id = store.create_run("Publish the finished brief to the team channel")
    result = relay.run(run_id, "Publish the finished brief to the team channel", [])
    assert result["status"] == "awaiting_approval"
    assert store.get_run(run_id)["status"] == "awaiting_approval"
    approval_id = result["approval_id"]
    resumed = relay.resume_after_approval(run_id, approval_id, approved=True)
    assert resumed["status"] == "completed"
    assert store.get_run(run_id)["status"] == "completed"


# --- Meko shared memory ---------------------------------------------------

def test_meko_unavailable_without_key():
    from app.meko import MekoMemory
    m = MekoMemory()
    assert m.available is False


def test_meko_remember_and_recall_shapes(monkeypatch):
    from app.meko import MekoMemory

    m = MekoMemory(api_key="k", datapack_id="dp", conversation_id="conv")
    calls = []

    def fake_tool(name, arguments):
        calls.append((name, arguments))
        if name == "memory_add":
            return {"results": [{"id": "mem-1", "memory": arguments["text"], "event": "ADD"}]}
        if name == "context_search":
            return {"results": {"memory": [
                {"id": "mem-1", "memory": "Public hosts only.", "score": 0.91, "agent_id": "claude-code:relay"}
            ], "knowledge_base": [
                {"id": "doc-1", "text": "ADR 0002: fetches are limited to public hosts.", "score": 0.72}
            ]}}
        raise AssertionError(name)

    monkeypatch.setattr(m, "_tool", fake_tool)
    assert m.remember("Public hosts only.", "claude-code:relay") == "mem-1"
    hits = m.recall("what about private addresses?", "codex:relay")
    assert [h["kind"] for h in hits] == ["memory", "knowledge"]
    assert hits[0]["agent"] == "claude-code:relay"
    assert calls[0][1]["agent_id"] == "claude-code:relay"
    assert calls[1][1]["agent_id"] == "codex:relay"


def test_meko_raises_typed_error(monkeypatch):
    from app.meko import MekoError, MekoMemory
    m = MekoMemory(api_key="k", datapack_id="dp", conversation_id="conv")
    monkeypatch.setattr(m, "_rpc", lambda method, params: {"error": {"message": "boom"}})
    try:
        m.recall("anything", "codex:relay")
    except MekoError:
        pass
    else:
        raise AssertionError("expected MekoError")
