# ADR-005: Configurable Routing, Embeddings, and LLM Providers

## Status

Accepted with unresolved provider-selection details.

## Decision

Keep routing, embedding, and LLM providers behind abstractions and configuration. No provider implementation or external service is mandated in Session 00.

## Rationale

Provider quality, costs, local availability, and assignment constraints require experimentation and replacement.

## Consequences

Contracts define provider-neutral inputs/outputs. Provider-specific capabilities and failures must be documented. Route snapshots preserve the selected provider identity and relevant output.
