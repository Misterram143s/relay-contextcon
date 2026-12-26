# ADR 0002: Fetches are limited to public hosts

Status: accepted
Date: 2026-12-26

## Context

The fetch tool takes a URL chosen by a model. That makes it an SSRF primitive if it is not constrained: a model can be talked into `http://169.254.169.254/` or an internal hostname by text on a page it just read.

## Decision

Resolve the host first, then reject the request unless every resolved address is public. Check the resolved addresses rather than the hostname string, because DNS is the usual way around a name-based check. On top of that: scheme allowlist, optional domain allowlist, streamed read with a byte cap, capped redirects, per-run fetch budget.

## Consequences

- A page behind a private network is unreachable, including deliberately.
- Hostnames that resolve to both public and private addresses are rejected outright.
