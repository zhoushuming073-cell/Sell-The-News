# Agent memory

`research/integrated/memory.py` provides the append-only memory layer used by
watchlist research. It keeps the existing `agent_snap`, `agent_note`, and
`agent_report` tables as a compatibility surface while exposing a common
point-in-time API.

## Storage model

- `memory_fact` stores atomic observations with `available_at`, optional
  `valid_from` and `valid_to`, source metadata, confidence, content hash, and
  an optional `revision_of` link.
- `memory_state` stores dated states such as the macro regime.
- `memory_episode` stores Agent opinions and reports. Lifecycle states include
  `active`, `expired`, `settled`, `superseded`, and `cancelled`.
- `memory_link` stores time-bounded relationships such as supplier or industry
  links.
- `memory_fts` is an FTS5 index over sanitized fact text. Structured filters
  and PIT cutoffs are applied after the text match.

All write helpers are idempotent by content hash. Values are bounded and
credential-like fields are redacted before persistence or indexing.

## Point-in-time reads

Use `facts`, `states`, `episodes`, `links`, `search`, or `agent_context.build_context`
with an explicit `as_of` timestamp during replay. A row is visible only when
its `available_at` is no later than that cutoff. Valid-time windows and latest
revisions are resolved inside the query. `backtest_memory.ReplayMemory` adds a
recursive guard that rejects payloads containing future `available`,
`published`, or `observed` timestamps.

## Legacy migration

`agent.setup()` calls `memory.setup()` and `memory.migrate_legacy()` on startup.
The migration is additive and repeatable.

- snapshots become `memory_fact` rows with `fact_type=agent_snapshot`
- notes become `memory_fact` rows with `fact_type=agent_note`
- reports become `memory_episode` rows with `episode_type=agent_report`

Existing rows are never rewritten or deleted. Running migration twice produces
no additional rows. Stores created before lifecycle columns existed receive
`invalid_when`, `closed_at`, and `closed_reason` through additive `ALTER TABLE`
migrations.

## Verification

Run from the desktop repository root.

```sh
python -m unittest -v \
  tests/workbench/test_memory.py \
  tests/workbench/test_memory_pit.py \
  tests/workbench/test_memory_migration.py
```

The memory-specific tests also cover SEC facts, financial trends, macro state,
news events, stock profiles, industry links, macro sensitivity, retrieval,
opinion lifecycle, conflict handling, prediction feedback, AgentContext,
backtest isolation, performance, and security.

## Limits

The layer uses the SQLite database supplied by the desktop research store. FTS5
is enabled when the host SQLite build includes it, with a structured `LIKE`
fallback otherwise. External sources remain responsible for supplying truthful
`available_at` timestamps. Memory does not fetch network data or bypass source
access controls.
