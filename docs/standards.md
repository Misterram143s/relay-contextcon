# Relay engineering standards

These are the rules every coding agent must follow when it changes this repository. They are written from the code that exists, not from a template. If a change needs to break one of these, the change includes an ADR explaining why.

## 1. Contracts before behaviour

- Every model reply is parsed into a pydantic model in `app/schemas.py` before anything acts on it.
- A schema has explicit bounds: string lengths, list sizes, allowed literals. No unbounded `dict` or `Any` crossing a layer boundary.
- A reply that fails validation is repaired once. A second failure ends the run with a fallback brief. Never "best effort" parse a malformed reply.
- Adding a field means adding it to the schema, the prompt's `responseSchema`, and a test.

## 2. Providers sit behind one interface

- `GeminiClient` and `OfflineClient` both implement `complete(task, state) -> Reply`. Nothing outside `app/llm.py` imports a provider SDK.
- Tests and CI use `OfflineClient`. A test that needs a network call is a broken test.
- Retries use exponential backoff. A 4xx that is not 429 fails immediately.

## 3. Every outbound fetch is bounded

- Scheme must be http or https.
- Every resolved address must be public. Loopback, private, link-local, reserved and multicast are rejected, checked on the resolved address and not on the hostname string.
- An optional domain allowlist is applied after resolution.
- Reads are streamed with a byte cap, redirects are capped, and each run has a fetch budget.

## 4. Claims carry sources or they are dropped

- A finding without a URL that this run actually fetched is dropped, never softened.
- If nothing was fetched at all, findings are kept but their confidence is capped and the brief says so.

## 5. Memory is idempotent

- Memory rows are keyed by a SHA-256 `content_hash`. Writing the same fact twice is a no-op.
- Memory writes never overwrite an existing row; they insert or ignore.

## 6. Risky actions stop

- A tool marked risky creates an approval row and sets the run to `awaiting_approval`. The run resumes only through an explicit decision.
- Three consecutive tool failures open the circuit and force a fallback brief.

## 7. Tests

- `pytest` must pass with no API key and no network.
- Every new tool gets a test for its rejection path, not only its happy path.
- The suite is run before any deploy.

## 8. Style

- Python 3.11, type hints on public functions, no bare `except`.
- Small modules: one responsibility per file in `app/`.
- Errors are typed (`SchemaError`, `ToolError`), never bare strings.
- No secrets in code. Configuration comes from the environment, and `.env` is never committed.

Last reviewed: 2026-12-26
