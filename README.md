# Relay

An autonomous research-ops agent. You give it a goal in plain English and a few seed URLs. It plans, works through tools, keeps durable memory, validates what it wrote, and hands back a brief where every claim carries the URL it came from.

Live demo: https://relay-agent-pi.vercel.app

## Why it exists

Most "AI agent" demos are a prompt wrapper around a chat box. Relay is built around the parts that decide whether an agent can be trusted with real work:

- **It cannot invent a source.** Every finding is checked against the URLs the run actually fetched. A finding with no fetched source is dropped, not softened.
- **It cannot wander off.** Fetches are limited to public hosts, an optional domain allowlist, a byte cap, a redirect limit and a per-run fetch budget.
- **It degrades honestly.** Rate limits, dead sources and malformed model output end in a smaller truthful brief, never a confident invention.
- **Risky tools stop for a human.** A tool marked risky pauses the run and asks for an explicit approval before it fires.
- **It remembers, once.** Findings go to SQLite memory keyed by a content hash, so the same fact stored twice is a no-op.

## How a run works

1. **Plan.** The model returns a small JSON plan, validated against a schema.
2. **Act.** Each turn it may call exactly one tool or hand back a brief. Every reply is parsed into `AgentAction`; a reply that does not fit is sent back once for repair, and a second failure ends the run with a fallback brief built only from tool output.
3. **Validate.** Findings whose `source_url` was never fetched are dropped and the drop is recorded in the trace.
4. **Finish.** The brief, the stats and every step land in SQLite and are visible in the trace viewer.

## Tools

| Tool | What it does | Guardrails |
| --- | --- | --- |
| `http_get` | Fetch a public page, return readable text | http/https only, no private or loopback hosts, optional domain allowlist, byte cap, 3 attempts with backoff, duplicate fetches short-circuited |
| `extract_links` | Pull absolute links out of a page you already fetched | capped at 40 |
| `store_record` | Write a finding to durable memory | deduplicated by SHA-256 of title + note + source |
| `recall` | Search memory from earlier runs | capped at 5 |
| `publish_brief` | Publish a finished brief externally | **risky**: pauses the run for a human approval |

## Running it

```bash
pip install -r requirements.txt
export GEMINI_API_KEY=...        # or RELAY_OFFLINE=1 for the deterministic policy
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000, paste a goal and some seed URLs, and watch the trace.

```bash
pytest -q     # 10 tests: guardrails, dedupe, budget, retries, schema repair, approvals
```

### Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `GEMINI_API_KEY` | empty | model key; without it the deterministic offline policy runs |
| `RELAY_MODEL` | `gemini-3.1-flash-lite` | model name |
| `RELAY_MAX_STEPS` | 10 | loop ceiling |
| `RELAY_MAX_FETCHES` | 6 | fetch budget per run |
| `RELAY_HTTP_TIMEOUT` | 10 | seconds per fetch |
| `RELAY_MAX_BYTES` | 200000 | response cap |
| `RELAY_ALLOWED_DOMAINS` | empty | comma separated allowlist |
| `RELAY_PACE` | 1.5 | seconds between model calls |
| `RELAY_SYNC` | off | run inside the request, for serverless hosts |
| `RELAY_DB` | `relay.db` | SQLite path |

## API

- `POST /api/runs` `{goal, seed_urls[]}` starts a run
- `GET /api/runs` lists runs
- `GET /api/runs/{id}` returns the run, its trace and its approvals
- `POST /api/runs/{id}/approve` `{approval_id, approved}` releases or rejects a risky tool
- `GET /healthz` reports model, budgets and memory size

## Layout

```
app/agent.py     the loop: plan, act, validate, finish
app/tools.py     tool registry, SSRF and allowlist guards, readable-text extraction
app/llm.py       Gemini client with backoff, offline policy, response schemas
app/schemas.py   typed contracts for every model reply
app/db.py        SQLite: runs, trace steps, memory, approvals
app/main.py      FastAPI surface
app/ui.py        the trace viewer
```

## Known limits

- Single-process SQLite; fine for one instance, not for a fleet.
- The model is asked for one tool call per turn, which is simple and auditable but slower than parallel tool use.
- Free model tiers rate-limit; the runtime backs off and closes honestly rather than queueing work.
- No authentication: this is a demo deployment, not a multi-tenant service.

MIT licensed.

## Shared memory across coding agents (Meko)

Relay's own rules used to live in a file that every tool copied and drifted from. They now live in one Meko datapack, `relay-adlc`, and any agent reads and writes the same context.

What is in the datapack:

- the project standards (`docs/standards.md`)
- four decision records (`docs/adr/0001` to `0004`)
- every decision an agent records at review time, as durable memory

Two calls do the work, both over Meko's MCP endpoint:

- `memory_add` saves a decision, attributed to the agent that made it (`claude-code:relay`, `codex:relay`, `cursor:relay`).
- `context_search` lets a different agent find it before it acts.

### Run the two-agent demo

```sh
export MEKO_API_KEY=...        # from Meko Cloud, Settings > API Keys
export MEKO_DATAPACK_ID=...    # the relay-adlc datapack

python3 agents/record_decisions.py --agent claude-code:relay
python3 agents/reviewer.py --agent codex:relay --meko off   # agent with no shared memory
python3 agents/reviewer.py --agent codex:relay --meko on    # same agent, same prompt, shared memory
```

Six changes are reviewed, four of which break a recorded decision.

| run | violations caught | false alarms |
| --- | --- | --- |
| `codex:relay`, no Meko | 0 / 4 | 0 |
| `codex:relay`, with Meko | 4 / 4 | 0 |

The reviewer's prompt does not change between the two runs. The only difference is whether it can read the datapack, which is the point: the knowledge belongs to the team, not to the agent.

### In the app

The web UI has a Shared memory panel: it lists the latest decisions with the agent that recorded them, and lets you record one as any of the three agents. `GET /api/meko/recent`, `POST /api/meko/remember` and `POST /api/meko/recall` expose the same thing.
