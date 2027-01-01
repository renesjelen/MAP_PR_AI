> RC6 Public Preview: for the current source distribution, evidence boundary and limits, see [release notes](releases/1.0.0-rc6.en.md). Earlier release-specific observations below remain historical.

# Architecture — code graph and engineering memory

[Русский](ARCHITECTURE.ru.md) · [Docs](README.md)

MAP_PR_AI indexes a particular checkout, not a fictional architecture inferred by a model. Each relationship has a source or a stated basis. The graph does not replace runtime validation.

```mermaid
flowchart TD
  A["Source files, documentation, tests, Git"] --> B["Language extraction: AST / Tree-sitter / BSL"]
  B --> C["Symbol and call/import resolution"]
  A --> D["Framework adapters: routes, UI, data, config"]
  C --> E["Versioned project graph"]
  D --> E
  E --> F["Coverage, metrics, freshness"]
  E --> G["MCP / CLI: bounded verified context"]
  E --> H["Markdown atlas / HTML viewer"]
  I["Local task records and observations"] --> J["Handoff, change context, regression plan"]
  E --> J
  J --> G
  K["Optional local embeddings / summaries"] -.-> G
```

A source-location query verifies relevant files and returns a bounded excerpt. The Python call-position resolver handles selected import aliases/re-exports and lexical scope, refuses ambiguous cases and checks freshness. Dynamic dispatch, runtime decorators and indirect calls are not universally resolved.

Framework-specific adapters add relationships for supported routes, tables, templates, environment variables, scripts and configuration. Automatic grouping is derived from paths and structural relationships; author-provided rules have priority. Coverage probes are separate from mere graph size.

The engineering-memory layer records task handoff, decisions, reopened work and observed checks. A stored observation is tied to its source and state. A regression plan proposes what to check; it does not certify execution. Behavior comparisons compare recorded observations and do not execute arbitrary target code themselves.

The optional local model and embedding service can improve retrieval but are not the source of structural truth. A missing parser degrades available evidence. The index observer reports changes; genuinely incremental graph maintenance and multi-repository graphs are planned.

For implementation entry points and all files see [module map](MODULES.md). For privacy boundaries see [security](../SECURITY.md).

### Interrupted primary publication

A primary update has one writer lock and a generation-specific pending record and backup set. Readers must refuse pending output. The writer validates its generation and destination digests before each published write and before completion. A completed writer cannot reopen its generation or recover a newer pending generation. Recovery accepts the previous schema-1 journal as well as schema 2; it verifies saved backup digests and keeps independent changes for a subsequent validation. If recovery cannot safely complete, retain the pending marker and retry `update` after correcting the underlying error. Never remove the marker to force a partial graph to appear current.

### Explicit structural maintenance

`map.cmd maintain --root <project>` reports missing, stale, pending or current structure and the independent enrichment state without writing or calling a model. `map.cmd maintain --root <project> --apply` refreshes the verified structure while preserving existing enrichment caches; repeated unchanged input does not rebuild. A saved change review reports the same read-only status and never silently replaces the graph that was used to plan the change. To explicitly authorize bounded local inference, use `--apply --enrich --max-items 200`; it is unavailable in active release scope or when models are disabled. Model-revision verification is not implied by matching cached IDs. No services or global hooks are installed.

### Static BSL write and federation boundary

`trace_flow` with `effect: "write"` requires a current verified graph and a unique BSL metadata identity. It recognizes only a direct local factory assignment followed by a no-argument `Write()` / `Записать()` in a straight-line procedure; unsupported branches, aliases, reassignment, unknown calls or duplicate extensions do not produce a write proof. The result gives the factory and write lines, not a 1C runtime observation. The default reference trace is unchanged. Federation refuses redirected manifest, scope, project roots and visible source paths, including Windows junctions. Duplicate declared roots are rejected without probing inactive project roots. This does not claim resistance to every adversarial filesystem race.
