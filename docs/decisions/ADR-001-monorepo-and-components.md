# ADR-001: Monorepo with Independent Components

## Status

Accepted for Session 00.

## Decision

Use one monorepo containing separate Core, Generator, Analyzer, RAG, and Evaluation component directories.

## Rationale

Independent component sessions can share formal contracts while the repository preserves assignment-wide consistency.

## Consequences

Components are deployed independently over time but share documentation and PostgreSQL conventions. Core is the control plane and infrastructure coordinator.
