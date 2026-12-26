"""Meko as the team's shared memory.

Every coding agent that touches this repo reads and writes the same Meko
datapack, so a decision one agent records is available to the next one without
anyone copying a rules file around.

Transport is Meko's MCP endpoint (JSON-RPC over HTTP). If Meko is not
configured, `MekoMemory.available` is false and Relay falls back to its local
memory table, so a run never depends on the network being up.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field


class MekoError(RuntimeError):
    """A Meko call failed. The caller decides whether to degrade or fail."""


@dataclass
class MekoMemory:
    api_key: str = ""
    mcp_url: str = "https://mcp.mekodata.ai/mcp"
    datapack_id: str = ""
    conversation_id: str = ""
    timeout: float = 20.0
    _next_id: int = field(default=0, repr=False)

    @property
    def available(self) -> bool:
        return bool(self.api_key and self.datapack_id)

    # -- transport ---------------------------------------------------------
    def _rpc(self, method: str, params: dict) -> dict:
        self._next_id += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params}).encode()
        req = urllib.request.Request(
            self.mcp_url,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": "relay-agent/1.0",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode()
        except urllib.error.HTTPError as exc:
            raise MekoError(f"meko http {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise MekoError(f"meko unreachable: {exc}") from exc
        for line in raw.splitlines():
            if line.startswith("data: "):
                return json.loads(line[6:])
        return json.loads(raw)

    def _tool(self, name: str, arguments: dict) -> dict:
        out = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if "error" in out:
            raise MekoError(f"{name}: {out['error']}")
        result = out.get("result") or {}
        if result.get("isError"):
            raise MekoError(f"{name}: {result}")
        text = "".join(p.get("text", "") for p in result.get("content", []) if p.get("type") == "text")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"text": text}

    def _ensure_conversation(self) -> str:
        if self.conversation_id:
            return self.conversation_id
        created = self._tool("conversation_create", {"datapack_id": self.datapack_id, "title": "relay shared memory"})
        payload = created.get("data") or created
        self.conversation_id = payload.get("conversation_id") or payload.get("id") or ""
        return self.conversation_id

    # -- the two calls the brief is built around ---------------------------
    def remember(self, text: str, agent: str) -> str:
        """Save a decision as durable memory, attributed to the agent that made it."""
        conv = self._ensure_conversation()
        out = self._tool(
            "memory_add",
            {"text": text, "conversation_id": conv, "agent_id": agent, "datapack_id": self.datapack_id},
        )
        results = out.get("results") or []
        return results[0].get("id", "") if results else ""

    def recall(self, query: str, agent: str, limit: int = 5) -> list[dict]:
        """Search the datapack's memory and knowledge base from another agent's side."""
        conv = self._ensure_conversation()
        out = self._tool(
            "context_search",
            {"query": query, "conversation_id": conv, "agent_id": agent,
             "datapack_id": self.datapack_id, "limit": limit},
        )
        bundle = out.get("results") or {}
        hits: list[dict] = []
        for row in bundle.get("memory") or []:
            hits.append({"kind": "memory", "text": row.get("memory", ""), "score": row.get("score"),
                         "agent": row.get("agent_id"), "id": row.get("id")})
        for row in (bundle.get("knowledge_base") or []):
            hits.append({"kind": "knowledge", "text": row.get("text") or row.get("content", ""),
                         "score": row.get("score"), "agent": None, "id": row.get("id")})
        hits.sort(key=lambda h: h.get("score") or 0, reverse=True)
        return hits[:limit]

    def recent(self, limit: int = 8) -> list[dict]:
        """The latest memories in the datapack, newest first."""
        conv = self._ensure_conversation()
        out = self._tool("memory_get_all", {"datapack_id": self.datapack_id,
                                            "conversation_id": conv, "page_size": limit})
        rows = out.get("memories") or (out.get("data") or {}).get("memories") or out.get("results") or []
        items = []
        for row in rows[:limit]:
            items.append({"id": row.get("id"), "text": row.get("data") or row.get("memory") or row.get("text", ""),
                          "agent": row.get("agent_id"), "created_at": row.get("created_at")})
        return items
