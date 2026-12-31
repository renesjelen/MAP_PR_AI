# MAP_PR_AI — Living Engineering Memory for AI Agents

[Русская версия](README.ru.md) · [Quick start](docs/QUICKSTART.md) · [RC6 notes](docs/releases/1.0.0-rc6.en.md) · [MIT](LICENSE)

![MAP_PR_AI: source graph, verified context, engineering memory](docs/assets/project-map.svg)

**1.0.0-rc6 · Public Preview · source distribution.**

MAP_PR_AI is a local-first code intelligence and engineering-memory MCP server. It maps repositories, records context tied to source and helps an agent continue work across sessions. It is not a coding agent, hosted service or guarantee of correct generated code.

| Capability | What it provides |
| --- | --- |
| Source graph | Symbols, imports, calls, UI entry points, HTTP routes, data structures, tests and documented decisions |
| Navigation | Focused source excerpts, Python import and SCIP navigation; conservative refusal for ambiguous references |
| Living map | Update and freshness checks, editable Markdown and HTML maps |
| Handoff | Task plans, saved review, checkpoints, revision-linked local check receipts and strict handoff validation |
| Analysis | Advisory change/coverage plans, scoped knowledge, federation and comparison of observed behavior |
| Local-first | Structural operation without a hosted model, optional local semantic search and enrichment |

## Get started

Python 3.10+ and a disposable project copy. Install dependencies from source; optionally build a local wheel for MCP configuration.

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[tokens,scip]"
$root = Join-Path $env:TEMP ("map-pr-ai-demo-" + [guid]::NewGuid().ToString("N"))
Copy-Item -Recurse examples\onboarding $root
.\.venv\Scripts\python.exe map.py version
.\.venv\Scripts\python.exe map.py setup --root $root --no-models
.\.venv\Scripts\python.exe map.py call --root $root --no-models agent_start --max-tokens 768
```

[Full instructions: connect an MCP client and resume work](docs/QUICKSTART.md).

## Observations and limits

Structural maps have been produced for 29 third-party repositories, including Aider, GitNexus, Serena and SCIP. Semantic enrichment is a separate step. This demonstrates practical indexing scale, not measured superiority or validated accuracy across all repositories. [Earlier benchmark history](docs/BENCHMARKS.md) is not RC6 acceptance evidence.

The full candidate was checked against its file manifest. A full RC6 regression run and independent version-1.0 acceptance are **not completed**. Check execution is explicit; local receipts are not independent attestations and arbitrary commands are not sandboxed. Platform qualification, process-tree termination, runtime ACLs, dynamic-language resolution and measured agent benefit remain open.

## Documentation

- [Current release and limits](docs/releases/1.0.0-rc6.en.md)
- [Agent workflow](docs/AGENT-WORKFLOW.md), [architecture](docs/ARCHITECTURE.md), [examples](docs/EXAMPLES.md) (earlier-version reference; see current quick start for commands)
- [Project history](docs/HISTORY.md), [engineering journal](https://patola.ru/journal/ai-code-map-bsl-atlas-to-spannercg)
- [Changelog](CHANGELOG.md), [security](SECURITY.md), [contribution guide](CONTRIBUTING.md)
- [Code of conduct](CODE_OF_CONDUCT.md), [citation metadata](CITATION.cff)

MAP_PR_AI grew out of work with 1C/BSL, DepMap and [SKKKK](https://github.com/renesjelen/SKKKK). Related approaches include [Google SpannerCG](https://github.com/cloudspannerecosystem/spannercg) and [CodeGraph](https://github.com/colbymchenry/codegraph); there is no controlled superiority claim.

Project-authored source is MIT. Third-party components retain their [notices](THIRD_PARTY_NOTICES.md). This preview excludes native executables, precompiled grammars, bundled runtime, tokenizer cache, model weights, real project indexes and private work logs. The previously published G6 viewer asset and its license are retained unchanged. Portable binaries are deferred until redistribution review.
