#!/usr/bin/env python3
"""Agent A: record the team's decisions in Meko, once.

This is the half of the loop that used to be a rules file copied into each
tool. Run it once; every other agent then reads the same decisions.

    python3 agents/record_decisions.py --agent claude-code:relay
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.meko import MekoError, MekoMemory  # noqa: E402

DECISIONS = [
    ("ADR 0002", "Every outbound fetch resolves the host first and rejects any address that is not public. "
                 "Rule keyword: public hosts."),
    ("ADR 0004", "Memory writes are keyed by a SHA-256 content hash and insert-or-ignore, so re-running a goal "
                 "never duplicates a fact. Rule keyword: content hash."),
    ("ADR 0001", "Every model reply is parsed into a bounded schema before anything acts on it, repaired once, "
                 "and a second failure ends the run with a fallback brief. Rule keyword: contracts first."),
    ("ADR 0003", "Tests run against the deterministic offline client and never call a live model endpoint. "
                 "Rule keyword: offline client."),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", default="claude-code:relay")
    args = ap.parse_args()

    memory = MekoMemory(
        api_key=os.getenv("MEKO_API_KEY", ""),
        mcp_url=os.getenv("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp"),
        datapack_id=os.getenv("MEKO_DATAPACK_ID", ""),
    )
    if not memory.available:
        print("meko not configured: set MEKO_API_KEY and MEKO_DATAPACK_ID", file=sys.stderr)
        return 2

    for ref, text in DECISIONS:
        try:
            memory_id = memory.remember(f"{ref}. {text}", args.agent)
        except MekoError as exc:
            print(f"{ref}: failed - {exc}", file=sys.stderr)
            return 1
        print(f"{ref}: stored as {memory_id} by {args.agent}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
