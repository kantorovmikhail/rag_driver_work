# ADR-004: Ground-Truth Isolation

## Status

Accepted for Session 00.

## Decision

Only Generator and Evaluation database roles may access ground truth. Analyzer and RAG receive no ground-truth credentials or APIs.

## Rationale

Independent evaluation requires Analyzer and RAG to operate without reference-event data.

## Consequences

Ground-truth tables require role-level restrictions and review of every component contract. Evaluation is the sole ground-truth comparison boundary.
