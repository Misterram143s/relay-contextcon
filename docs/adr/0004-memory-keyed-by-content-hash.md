# ADR 0004: Memory is keyed by a content hash

Status: accepted
Date: 2026-12-26

## Context

The agent revisits the same sources across runs. Without a key, memory grows duplicates, and a brief starts citing the same fact five times.

## Decision

Each memory row stores a SHA-256 `content_hash` of the finding, with a unique constraint. Writes insert or ignore, so storing the same fact twice is a no-op rather than a duplicate.

## Consequences

- Re-running a goal does not inflate memory.
- Editing a fact produces a new row; the old one stays until it is explicitly removed.
- The hash covers the finding text and its source URL, so the same sentence from a different source is kept separately.
