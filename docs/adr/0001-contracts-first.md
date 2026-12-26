# ADR 0001: Contracts before behaviour

Status: accepted
Date: 2026-12-26

## Context

A model can return any shape. If the runtime acts on a reply before validating it, a single malformed field can widen what the agent is allowed to do, or crash the run mid-step.

## Decision

Every model reply is parsed into a pydantic model with explicit bounds before anything acts on it. Providers also get a `responseSchema`, but local validation still runs, because a provider-side schema is a hint and not a guarantee. A reply that fails validation is repaired once; a second failure ends the run with a fallback brief built only from tool output.

## Consequences

- A malformed reply costs at most one extra model call.
- New capabilities require a schema change and a test, which is the intended friction.
- The agent cannot invent a new action type at runtime.
