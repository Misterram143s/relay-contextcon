# Architecture

Relay is one process with five layers. Each layer exists to answer a specific failure question.

## 1. Contracts (`app/schemas.py`)

Every model reply is data before it is an action. `Plan`, `AgentAction`, `Brief` and `Finding` are pydantic models with length and type bounds. A reply that does not fit raises `SchemaError`; the runtime repairs once and then falls back. The point: a model cannot widen its own permissions by returning a shape nobody validated.

Gemini is also given a `responseSchema` per task, so the provider enforces the shape before we ever parse it. Local validation still runs, because provider-side schema is a hint, not a guarantee.

## 2. Model access (`app/llm.py`)

`GeminiClient` and `OfflineClient` share one interface: `complete(task, state) -> Reply`. Retries use exponential backoff, with a longer curve for 429s. A 4xx that is not a rate limit fails immediately, because retrying a bad request wastes quota. `OfflineClient` is a deterministic policy that drives the same loop in tests and CI, so the whole system is exercised without a key or a network.

## 3. Tools (`app/tools.py`)

Each tool is a small function with an explicit contract. The fetch path is the dangerous one, so it is the most defensive:

1. scheme must be http or https
2. host must resolve, and every resolved address must be public (no loopback, private, link-local, reserved or multicast)
3. optional domain allowlist
4. streamed read with a byte cap, so a huge page cannot exhaust memory
5. redirects capped, upstream errors retried with backoff

The SSRF check is on the resolved addresses, not the hostname string, because DNS is the usual way around a name-based check.

## 4. The loop (`app/agent.py`)

```
plan -> [act -> tool] x N -> validate -> brief
```

- A step and fetch budget bounds the run.
- Three consecutive tool failures open the circuit and force a fallback brief.
- A risky tool creates an approval row and sets the run to `awaiting_approval`; the run resumes only through an explicit decision.
- The validator drops findings whose source URL was never fetched in this run. If nothing was fetched at all, findings are kept but their confidence is capped, and the brief says so.

## 5. Persistence (`app/db.py`)

Four tables: `runs`, `steps`, `memory`, `approvals`. Memory rows carry a unique `content_hash`, so storing the same finding twice is a no-op rather than a duplicate. The trace is append-only and ordered, which is what makes the viewer an audit trail rather than a log.

## Failure modes and what happens

| Failure | Behaviour |
| --- | --- |
| Model returns junk | one repair attempt, then a fallback brief from tool output only |
| Provider rate limits | backoff, then an honest early finish |
| Source refuses the fetch | recorded as a failed observation, the agent tries another source |
| Agent loops on one URL | duplicate fetches short-circuit; the budget caps the rest |
| Risky tool requested | run pauses, approval required |
| Process dies mid-run | the run stays `running` in SQLite; the trace shows the last step |

## Deployment

The same code runs two ways: `uvicorn` for local use, and a Vercel Python function for the demo (`api/index.py`, `RELAY_SYNC=1` so the run completes inside the request). SQLite lives at `/tmp` there, which is per-instance and resets on cold start. That is acceptable for a demo and called out in the README.
