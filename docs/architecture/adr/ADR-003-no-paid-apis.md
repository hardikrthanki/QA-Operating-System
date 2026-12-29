# ADR-003: No paid AI APIs in the initial application

## Decision

The initial PIOS application does not call paid AI APIs. Manual review and optional local Ollama remain the supported paths.

## Why

The execution plan sets a local-first budget and says paid inference is revisited only after value and cost are measured.

## Consequence

Stage 1 does not add cloud model clients, API keys, or usage billing.
