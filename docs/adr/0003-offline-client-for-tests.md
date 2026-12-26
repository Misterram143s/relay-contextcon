# ADR 0003: A deterministic offline client drives the tests

Status: accepted
Date: 2026-12-26

## Context

Tests that call a real model are slow, cost quota and fail for reasons unrelated to the code. A test suite that needs an API key cannot run in CI or on a fresh clone.

## Decision

`OfflineClient` implements the same `complete(task, state) -> Reply` interface as `GeminiClient` and returns a deterministic policy: plan, act, then brief. Every test runs against it, so the whole loop, the schema repair path and the circuit breaker are exercised with no key and no network.

## Consequences

- The suite is fast and runs anywhere.
- Model quality is not covered by tests; it is covered by the live demo and the run traces.
- A behaviour change that only shows up with a real model must be checked manually before a deploy.
