# ContextCon submission: Relay with shared project memory

## Challenge

Challenge 1 - One Memory, Every Coding Agent (coding agents and the ADLC).

## The problem we picked

Engineering teams now run several coding agents at once. Each one starts from zero, so the team's standards get copied into per-tool rules files that drift, and a decision made in one agent's session is invisible to the next. The knowledge belongs to the team, but it lives inside tools.

## What we built

Relay is an agent runtime with a bounded tool loop. For this challenge its memory layer moved out of the repo and into one Meko datapack, `relay-adlc`.

- **Codified the project.** `docs/standards.md` (eight rules taken from the code that exists) and four decision records in `docs/adr/` are the team's context.
- **One datapack, many agents.** Decisions are written with `memory_add` and read with `context_search` over Meko's MCP endpoint. Each memory carries the agent that made it: `claude-code:relay`, `codex:relay`, `cursor:relay`.
- **Learn once, apply everywhere.** Agent A records a decision. Agent B, a different agent with the same prompt, finds it before it reviews a change.
- **Visible in the app.** The Relay web UI has a Shared memory panel that lists recent decisions with their author, and lets you record one as any of the three agents.
- **Traceable.** Every recall is a Meko call, so the decision an agent used is visible in the datapack's traces.

## The measurement

Six proposed changes, four of which break a recorded decision. Same reviewer code, same prompt, same model policy; the only variable is whether the agent can read the datapack.

| reviewer | violations caught | false alarms |
| --- | --- | --- |
| `codex:relay`, no Meko | 0 / 4 | 0 |
| `codex:relay`, with Meko | 4 / 4 | 0 |

Reproduce: `python3 agents/record_decisions.py --agent claude-code:relay`, then `python3 agents/reviewer.py --agent codex:relay --meko off` and `--meko on`.

## Meko features used

Datapack, knowledge base documents (standards and ADRs), memory (`memory_add`, `memory_get_all`), `context_search`, conversations for trace nesting, and the MCP endpoint as the only integration surface.

## Live

https://http--relay-ctx--default--parsika-jampanna.sprites.app

## Stack

Python 3.11, FastAPI, pydantic contracts, MCP over HTTP, Meko Cloud, running on a Fly.io Sprite.

## What is not finished

- Knowledge-base file upload through the API is not registering yet (memory path is unaffected); the standards are therefore stored as memories as well as in the repo.
- The model call runs on Relay's deterministic offline policy in the public deployment (no model key there); memory, recall and the MCP path are live against Meko Cloud.
