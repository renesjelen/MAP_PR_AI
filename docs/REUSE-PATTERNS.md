# Research-derived patterns / Практические результаты изучения аналогов

The implementation remains local-first and uses the existing graph, receipt and coverage ledger. No third-party source files or external runtimes were added. References describe implementation patterns; each upstream repository retains its own license.

| Pattern | Upstream reference | RC8 mechanism |
| --- | --- | --- |
| Bounded symbol-level reverse dependency traversal | [CodeGraphContext](https://github.com/CodeGraphContext/CodeGraphContext), codebase-memory-mcp test-impact reach, GitNexus public interface | `impact(mode=witnesses)`: page, depth, exact vs advisory path, line and anchor state |
| Indexed symbol lookup, no repeated full symbol scan for exact keys | Local graph stores such as codebase-memory-mcp and Ariadne Graph | Graph-local lazy lookup index, per visible node dictionary |
| Historical test execution guides the next run | [pytest-testmon](https://github.com/tarpas/pytest-testmon), pytest-cov | `regression_plan(runtime_evidence=true)` from the existing imported evidence ledger; never skips checks |
| Budget and recoverable local indexing | Aider repo map, CodeRAG context builders, incremental graph tools | Offline inventory and checkpointed, bounded enrichment; implementation-first path heuristic |

## Usage

```powershell
python map.py call --root $root --no-models impact --query "src/app.py::handle" --mode witnesses --depth 4 --max-tokens 1800
python map.py call --root $root --no-models regression_plan --args '{"runtime_evidence":true}'
python map.py enrichment-status --workspace "D:\projects"
python map.py enrich --root $root --max-items 200
```

The witness mode accepts exact qualified symbols and file paths; use `offset` and `since` (the returned revision) for stable paging. Its static call chain is not proof of runtime execution. For legacy maps, returned text anchors can be checked against saved files while full structural freshness remains unverified.

## Real-map observations, January 1 2027

Aider: `RepoMap.get_ranked_tags_map` → `get_ranked_tags_map_uncached` → `token_count`, recorded call lines 617 and 687. The chain is statically resolved; the legacy file text hashes matched. The old file-only impact request for a qualified function returned “file not found”.

AgentCheckpoint: `cmd_resume` → `verify_checkpoint` → `normalize_root`, recorded call lines 389 and 82. The script's registration through a function reference is advisory, not a proven execution edge.

Lookup-only local Windows microbenchmark, 200 qualified exact-symbol queries against the same in-memory graph (no model, graph loading excluded). All IDs returned identically; timings are a single observation:

| Repository | Nodes | Linear scan | Indexed including lazy construction | Warm indexed |
| --- | ---: | ---: | ---: | ---: |
| GitNexus | 71,418 | 3.989 s | 0.209 s | 0.00015 s |
| codebase-memory-mcp | 38,845 | 1.919 s | 0.098 s | 0.00087 s |
| Entire CLI | 32,908 | 1.705 s | 0.072 s | 0.00015 s |
| Aider | 2,778 | 0.115 s | 0.0034 s | 0.0013 s |

These are lookup costs only, not MCP response times, model token savings or independent proof of improved task completion.

## License and next decisions

GitNexus's noncommercial code is not redistributed under the project's MIT license. Useful behavior can be independently implemented. MIT and Apache-2.0 upstream components can be considered with their required notices; projects without a verified license are not copied. Existing MAP_PR_AI mechanisms already cover task continuity, explicit check contracts, scoped source evidence, SCIP navigation, optional embeddings and incremental facts. The comparison does not imply a feature-for-feature clone, signed third-party attestation, universal compiler-accurate navigation or independent benchmark superiority.

Русский: RC8 использует существующие локальные структуры, не вводит параллельную БД знаний и ничего не заимствует из несовместимых лицензий. Сравнение подтверждает отдельные механизмы, а не превосходство всего продукта.
