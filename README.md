# MAP_PR_AI

**Local, evidence-backed project context for AI coding agents.**

MAP_PR_AI combines a queryable code graph with developer-facing project maps, source-grounded navigation and continuity between coding sessions. It originated in work on 1C/BSL, including the early DepMap tool, and the open-source [SKKKK](https://github.com/renesjelen/SKKKK) project. See the [historical note](docs/HISTORY.md). It is an independent Python tool, not a coding agent.

> Private preparation snapshot: 0.19.0. Experimental, not a production-ready public release. The Windows portable build is separate; this repository contains source code, examples and tests, not the bundled Python runtime, parser binaries or real project indexes.

## What it does

- Maps symbols, imports, calls, UI entry points, HTTP routes, data structures, tests and documented architectural decisions.
- Exposes project navigation over MCP (stdio) and a local CLI. Source locations and ambiguous relationships remain visible; an inferred link is not proof.
- Produces a standalone HTML graph and readable Markdown; works locally without a hosted model for structural navigation.
- Preserves task state, change scope, relevant tests and handoff information across sessions. Review changes against a previous baseline before rebuilding.
- Compares selected observable behavior on controlled fixtures. A matching static graph alone is not proof of equivalent behavior.
- Provides optional semantic search and local-model integrations. BSL support and dynamic resolution are partial.

## Source checkout (Windows, Python 3.10+)

Create a virtual environment in the checkout:

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[tokens]"
.\.venv\Scripts\python.exe -m projectmap version
```

Choose an existing project directory, preferably a disposable copy of the bundled onboarding demo. Inspect its exclusions first. For example, from the checkout:

```powershell
$root = Join-Path $env:TEMP ("map-pr-ai-demo-" + [guid]::NewGuid().ToString("N"))
Copy-Item -Recurse examples\onboarding $root
.\.venv\Scripts\python.exe map.py setup --root $root
.\.venv\Scripts\python.exe map.py call --root $root agent_start --max-tokens 768
.\.venv\Scripts\python.exe map.py call --root $root task_context --query "Where is the cart total computed?"
.\.venv\Scripts\python.exe map.py mcp-config --root $root
```

The setup and update commands write generated index/configuration into the target project. The tool also offers explicit install flags for MCP configuration and Git hooks; review them before use. The generated viewer is stored under the target project's `.projectmap/out/`. Missing Tree-sitter grammars can be downloaded by the language pack on first use; thereafter the cached parser can run locally. Local embedding/model services are optional. No history import is required; history and Codex session ingestion are explicit opt-ins.

## Evidence and limits

Candidate 0.19.0 passed 484 automated tests in its packaged Windows environment. On a limited set of controlled Python call-resolution fixtures, full target-set matches improved from 11/21 to 21/21. A distinct 20-question Qwen 27B experiment improved from 8/20 to 10/20 with autonomous tool selection (52,306 → 39,844 tokens); the newer autonomous mode still failed all six required refusals. With a known call position and prepared deterministic context, the modified workflow gave 20/20 using 3,592 tokens. These are separate experimental protocols, not a universal performance claim or comparison against another product. See [release notes](RELEASE-0.19.0.md) and the [benchmark protocol](docs/BENCHMARKS.md). The clean-copy baseline was independently rerun: [verification report](docs/VERIFICATION-0.19.0.md).

True incremental graph updates, SCIP integration, cross-repository navigation, and independent end-to-end handoff and behavior-transfer validation are planned. Full Linux/macOS qualification is pending.

## Development

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q tests
```

The original package documentation is available in [Russian](README.portable.ru.md); portable bundle instructions should not be confused with source-checkout instructions. The [client example](client/README.md) is optional. [Security and privacy](SECURITY.md) describes the boundaries. [Third-party notices](THIRD_PARTY_NOTICES.md) records bundled components and remaining release checks.

## License

MIT for project-authored sources, following the original SKKKK license. Bundled third-party files retain their own notices. Dependency and distributable-runtime review is part of the public-release gate.
