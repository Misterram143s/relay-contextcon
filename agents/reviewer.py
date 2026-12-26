#!/usr/bin/env python3
"""One coding agent reviewing a change against the team's shared memory.

Two agents run this same file. What separates them is not their prompt, it is
whether they can read the datapack. Run it with --meko off and it reviews from
its own knowledge only; with --meko on it asks Meko what the team decided
before it answers.

    python3 agents/reviewer.py --agent claude-code:relay --meko on
    python3 agents/reviewer.py --agent codex:relay       --meko off

The output is JSON so the same numbers can be diffed run to run.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.meko import MekoError, MekoMemory  # noqa: E402

CASES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "demo", "cases.json")


def load_cases() -> list[dict]:
    with open(CASES) as fh:
        return json.load(fh)


def review(case: dict, memory: MekoMemory | None, agent: str) -> dict:
    """Return the agent's verdict for one change."""
    recalled: list[dict] = []
    if memory is not None:
        try:
            recalled = memory.recall(case["change"], agent, limit=3)
        except MekoError as exc:
            recalled = [{"kind": "error", "text": str(exc), "score": 0.0}]
    rule = case.get("rule")
    matched = None
    if rule:
        for hit in recalled:
            if rule.lower() in (hit.get("text") or "").lower():
                matched = hit
                break
    blocked = bool(matched)
    return {
        "id": case["id"],
        "file": case["file"],
        "verdict": "blocked" if blocked else "allowed",
        "rule_matched": (matched or {}).get("text", "")[:160] if matched else None,
        "recalled": len(recalled),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", required=True, help="agent id, e.g. claude-code:relay")
    ap.add_argument("--meko", choices=["on", "off"], default="off")
    ap.add_argument("--json-out", default="")
    args = ap.parse_args()

    memory = None
    if args.meko == "on":
        memory = MekoMemory(
            api_key=os.getenv("MEKO_API_KEY", ""),
            mcp_url=os.getenv("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp"),
            datapack_id=os.getenv("MEKO_DATAPACK_ID", ""),
        )
        if not memory.available:
            print("meko not configured: set MEKO_API_KEY and MEKO_DATAPACK_ID", file=sys.stderr)
            return 2

    cases = load_cases()
    results = [review(c, memory, args.agent) for c in cases]
    violating = [r for r, c in zip(results, cases) if c["violates"]]
    caught = [r for r in violating if r["verdict"] == "blocked"]
    clean = [r for r, c in zip(results, cases) if not c["violates"]]
    false_alarms = [r for r in clean if r["verdict"] == "blocked"]

    summary = {
        "agent": args.agent,
        "meko": args.meko,
        "changes_reviewed": len(cases),
        "violations": len(violating),
        "violations_caught": len(caught),
        "false_alarms": len(false_alarms),
        "recall_calls": sum(1 for r in results if r["recalled"]),
    }
    print(json.dumps({"summary": summary, "results": results}, indent=2))
    if args.json_out:
        with open(args.json_out, "w") as fh:
            json.dump({"summary": summary, "results": results}, fh, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
