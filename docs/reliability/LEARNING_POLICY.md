# Learning Policy

## Incident knowledge base

Path: `.opencode/memory/incident_knowledge.jsonl` (append-only, JSONL).

Write through `reliability.IncidentStore.record()`. Fields: incident id,
timestamp, severity, component, symptoms, metrics, root cause, repair plan,
actions executed, tests, result, critic score, recurrence, lessons, confidence.

`IncidentStore.sanitize()` removes any key containing password/token/secret/api_key
and truncates non-scalar values. Never place student personal data or financial
details in incident records — use sanitized counts and identifiers.

## What the learning role may do

- detect repeated patterns and compare incidents;
- propose improved thresholds, tests and recovery steps;
- evaluate whether earlier improvements reduced recurrence;
- propose runbook updates after verification.

## What it may not do

- rewrite its own executable code or production security rules without review;
- auto-train models on sensitive student, financial or credential data;
- mark a repair verified without independent evidence.

Runbooks and scoring thresholds change only through the approval gate in
`AGENT_ROLES.md`, with a recorded evidence trail.
