# MAP_PR_AI — local code graph and engineering memory for AI coding agents

[Русская версия](README.ru.md) · [Documentation](docs/README.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)

[Project history: from BSL Atlas and DepMap to MAP_PR_AI and SpannerCG](https://patola.ru/journal/ai-code-map-bsl-atlas-to-spannercg) (Russian).

![MAP_PR_AI: source graph, verified context, engineering memory](docs/assets/project-map.svg)

**A local-first code intelligence and project mapping MCP server for coding agents.** Navigate source code, understand architecture, constrain context and resume work across sessions with evidence tied to the current revision.

MAP_PR_AI is a Python tool, not a coding agent. It combines static code analysis, a queryable knowledge graph, optional local semantic search, task handoff and behavior comparison. It grew out of 1C/BSL work (including DepMap) and the [SKKKK](https://github.com/renesjelen/SKKKK) project. [History →](docs/HISTORY.md)

**Version 0.19.0 · experimental candidate · [MIT](LICENSE) · Windows x64 verified.**

## Why a project map?

An agent can find a function with ordinary search, but that does not establish which function is actually called, why it is there, which files a change affects, or what a previous agent already verified. MAP_PR_AI connects those questions without treating guessed relationships, documentation or past test results as proof of current behavior.

| Capability | What you get |
|---|---|
| Code graph | Symbols, imports, calls, UI entry points, HTTP routes, data structures, tests and documented decisions |
| MCP and CLI | Source-grounded navigation and focused excerpts; ambiguous references are explicitly identified |
| Architecture map | Explainable subsystem grouping, Markdown atlas and standalone HTML viewer |
| Engineering memory | Task state, change scope, related tests and handoff records |
| Change and behavior | Advisory impact/regression plans and comparison of recorded observable behavior |
| Local-first | Structural navigation without hosted LLMs; optional BGE-M3 embeddings/local model; initial parser downloads may require the Internet |

### Related projects

[Google SpannerCG](https://github.com/cloudspannerecosystem/spannercg) focuses on code-graph navigation and impact analysis using Spanner (shared Cloud Spanner Graph or local Spanner Omni). [CodeGraph](https://github.com/colbymchenry/codegraph) provides local tree-sitter-based code navigation with SQLite and MCP. MAP_PR_AI combines source navigation with engineering-memory records tied to a revision: task handoff, related tests and advisory change/behavior checks. The current release is experimental; these tools have overlapping goals, and no controlled head-to-head benchmark has been run.

## Quick start — source checkout

Use Python 3.10+ and a separate test copy of a project. Windows x64 is the verified platform; other platforms are not yet qualified. This repository does **not** contain the portable runtime, real projects or their indexes.

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[tokens]"
.\.venv\Scripts\python.exe -m projectmap version
$root = Join-Path $env:TEMP ("map-pr-ai-demo-" + [guid]::NewGuid().ToString("N"))
Copy-Item -Recurse examples\onboarding $root
.\.venv\Scripts\python.exe map.py setup --root $root
.\.venv\Scripts\python.exe map.py call --root $root agent_start --max-tokens 768
.\.venv\Scripts\python.exe map.py call --root $root task_context --query "Where is the cart total computed?"
.\.venv\Scripts\python.exe map.py mcp-config --root $root
```

Open the generated `.projectmap/out/map.html` in your demo project. Review the printed MCP configuration before adding it to your client. Setup and updates write generated data to the target project; editor installation and history import are explicit opt-ins. [Full setup and verification guide](docs/QUICKSTART.md).

Example of resolving a Python call at its source position:

```text
get_symbol_source(query="quote.prepare", at="entry.py:6", max_tokens=512)
```

The tool returns the definition and import-chain evidence, or refuses if it cannot establish a unique target. See [0.19.0 release notes](docs/releases/0.19.0.en.md).

## Measured evidence, not promises

| Experiment | Results |
|---|---|
| Clean baseline on a copied Windows test environment | **484 / 484 tests passed** |
| 0.19.0 controlled Python call-target sets | 11/21 → 21/21 |
| 0.17.1, 16 questions × 2 | 22/32 → 28/32; 132,308 → 80,882 tokens with client filter |
| 0.19.0, autonomous Qwen 27B | 8/20 → 10/20; 52,306 → 39,844 tokens; all six required abstentions still failed |
| Different workflow: supplied call position and prepared context | 20/20; 3,592 tokens |

These are separate, scoped experiments. They do not prove superiority over CodeGraph, SpannerCG, GitNexus or any other tool. [Benchmark protocol](docs/BENCHMARKS.md) · [Verification report](docs/VERIFICATION-0.19.0.md).

## Documentation

- [Architecture and data flow](docs/ARCHITECTURE.md)
- [Agent workflow and MCP instructions](docs/AGENT-WORKFLOW.md)
- [Module-by-module source index (EN/RU)](docs/MODULES.md)
- [Examples and client](docs/EXAMPLES.md)
- [Test and contribution guide](CONTRIBUTING.md)
- [Roadmap and release history](CHANGELOG.md)
- [Security and privacy](SECURITY.md) · [Third-party notices](THIRD_PARTY_NOTICES.md)

**Current limits:** dynamic Python resolution and BSL support are partial; verified index construction still performs a full build even though change observation exists. SCIP, true incremental indexing, cross-repository navigation and independent handoff/behavior-transfer trials are planned. The user-facing CLI/viewer currently includes Russian text; the source documentation is bilingual, not a claim of full application localization.

The repository uses [MIT](LICENSE) for project-authored sources, while third-party components keep their own notices. No real project index, private conversation history, model weights or bundled runtime is included.
