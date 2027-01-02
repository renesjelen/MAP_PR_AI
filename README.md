# MAP_PR_AI — Local MCP Code Graph and Engineering Memory for AI Agents

[![README in Russian](https://img.shields.io/badge/README-RU-2563eb?style=for-the-badge)](README.ru.md) **[Читать по-русски](README.ru.md)** · локальная карта кода и инженерная память, в том числе для 1С/BSL.

[![Candidate source checks](https://github.com/renesjelen/MAP_PR_AI/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/renesjelen/MAP_PR_AI/actions/workflows/checks.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE) ![RC8](https://img.shields.io/badge/Status-1.0.0--rc8-orange.svg)

> [!NOTE]
> **Engineering case study (Russian):** [AI agent context memory and MAP_PR_AI](https://patola.ru/journal/ai-agent-context-memory-six-days). The memory experiment, project maps, revision-bound evidence and the measured limits of the approach.

[Русская версия](README.ru.md) · [Quick start](docs/QUICKSTART.md) · [Context recovery](docs/RETURN.en.md) · [RC8 notes](docs/releases/1.0.0-rc8.en.md) · [AI reading guide](llms.txt) · [MIT](LICENSE)

MAP_PR_AI is a local-first Model Context Protocol (MCP) server and command-line tool that builds a code graph and maintains project context for AI coding agents. It helps an agent navigate an existing repository, inspect source evidence, track a planned change and hand unfinished work to another session without relying solely on conversation history. It is not a coding agent, hosted service or guarantee of correct generated code.

**1.0.0-rc8 · Release Candidate · public source preview.** The [tested source revision](https://github.com/renesjelen/MAP_PR_AI/commit/108857af2480d34166f06dd1e20c676a35ec073a) passed 1,035 Windows and 1,037 Linux tests (zero failures); a two-hour sustained test passed 334 updates and 24,016 MCP calls. See [RC8 verification and limits](docs/releases/1.0.0-rc8.en.md). Independent 1.0 qualification remains separate; existing tags are unchanged.

## Context recovery: measured before / after

| Scenario | Before (tokens) | After (tokens) |
| --- | ---: | ---: |
| Full `agent_start` response → fresh `mode: return` | 2,613 | **423** |
| Compact response → unchanged state with retained receipt | 423 | **38** |
| Native → compact first MCP request, equivalent tested result | 6,834 | **1,876** |
| Six working-file texts → authored summary of one Qwen run | 35,631 | **85** |

These are distinct measurements, not a single end-to-end or billing benchmark. The 85-token note describes one concrete run, not all information in six files. The 38-token response requires the previously retained packet and its receipt. [Recovery case study (Russian)](https://patola.ru/journal/codex-context-token-cost-map-pr-ai) · [RC8 protocol evidence](docs/releases/1.0.0-rc8.en.md) · [Return mode and hooks](docs/RETURN.en.md). The [recovery implementation](https://github.com/renesjelen/MAP_PR_AI/commit/9b819d39f1207e41397d98c72b90fd9ceb3afd66) passed **1,041 Windows tests, 9 skipped, 0 failures**; existing stable-release acceptance requirements remain separate.

## Install directly from GitHub

With Git and Python 3.10+ installed, activate a virtual environment and run:

```bash
python -m pip install "projectmap[tokens,scip] @ git+https://github.com/renesjelen/MAP_PR_AI.git@main"
map-pr-ai version
```

This selects the current main candidate, not an immutable release tag. A clean Windows environment successfully installed [9b819d3](https://github.com/renesjelen/MAP_PR_AI/commit/9b819d39f1207e41397d98c72b90fd9ceb3afd66) directly from GitHub and ran model-free setup, CLI return and direct MCP (53 tools). Optional tokenization and SCIP dependencies are included; first dependency/parser setup may require network access. [Model-free quick start](#quick-start-build-a-code-map-without-a-model).

RC7 introduced [continuation and navigation reports](docs/CONTINUATION.md) that provide budgeted ambiguous-symbol results, line-to-commit lookup, check-history comparisons, declared run comparisons and advisory TypeScript SCIP references.

RC8 adds model-free enrichment inventory and bounded resume, symbol-level impact witnesses with source anchors, indexed exact-name lookup and optional observed-test rerun priorities. [Examples and evidence](docs/REUSE-PATTERNS.md).

![MAP_PR_AI: source graph, verified context, engineering memory](docs/assets/project-map.svg)


## Why use engineering memory alongside grep, LSP or RAG?

Text search locates matching strings, language servers provide semantic navigation where supported, and vector retrieval suggests relevant fragments. A coding agent also needs to know which decisions were recorded, which checks ran on which source snapshot, which evidence is stale and what remains unresolved. MAP_PR_AI complements those tools with a local, revision-aware graph and a task lifecycle; it does not replace a compiler, IDE or runtime instrumentation.

## Actual handoff output

A shortened JSON selection from the recorded synthetic checkpoint-cutoff integration run (RC8 development, commit [03a7411](https://github.com/renesjelen/MAP_PR_AI/commit/03a741153c9c158fa8f7564b0efd1e4d7ebf57aa)); see the [regression tests](tests/test_checkpoint_cutoff_c2.py). Paths of private generated artifacts are omitted; field values are preserved. A recorded local check is not independent acceptance.

```json
{
  "status": "PUBLISHED",
  "transfer": {
    "status": "RECORDED",
    "missing": [],
    "recorded_checks": 1,
    "strict_ready": true,
    "strict_blockers": [],
    "independent_acceptance": false,
    "execution_verified": false,
    "local_runner_checks": 1,
    "next_tool": "task_resume",
    "task": "cutoff"
  },
  "release_authorized": false
}
```

## Supported evidence and known limits

| Surface | Available | Boundary |
| --- | --- | --- |
| Python | Static AST, imports, selected call targets, data/control paths | Dynamic dispatch, reflection and ambiguous targets are not guessed |
| TypeScript | Advisory SCIP references with syntax alignment and partial-index fallback | External index freshness and unsupported definitions are reported; not a full compiler |
| 1C / BSL | Bilingual .bsl / .os procedures, common-module calls, supported exported XML object references and managed-form command handlers; limited straight-line write evidence | Configurator XML for supported catalogs, documents and information/accumulation registers; no complete EDT .mdo, event subscription or runtime analysis. XML adapter skips text above 1,000,000 UTF-8 bytes |
| Other languages | Tree-sitter/selected adapters and graph navigation | Relationship coverage varies by parser, language and framework |
| Offline structural use | --no-models, explicit setup and verified refresh | First setup may need dependencies/grammars; semantic enrichment is optional |
| Task lifecycle | Revision-bound receipts, scoped plans, checkpoints, strict handoff and resume | Local evidence, not independent outcome or proven autonomous agent transfer |
| Platforms | Windows and Linux source/wheel checks | macOS and named real IDE-agent integrations are not qualified |

## Source code entry points

- [Extraction dispatcher](projectmap/extract.py), [BSL extractor](projectmap/lang_bsl.py) and [BSL XML adapter](projectmap/adapter_bsl.py): parsing and supported static evidence.
- [Dependency resolution](projectmap/dependencies.py), [primary update](projectmap/primary_update.py) and [freshness](projectmap/freshness.py): incremental invalidation, publication and read-only verification.
- [MCP server](projectmap/mcp_server.py), [action context](projectmap/action_context.py), [compact catalog](projectmap/compact_catalog.py): tools and bounded context.
- [Decision anchors](projectmap/line_decisions.py), [checkpoint cutoff](projectmap/checkpoint_cutoff.py) and [handoff bundle](projectmap/handoff_bundle.py): authored decisions, evidence frontier and transfer.


## What can an AI coding agent do with MAP_PR_AI?

| Capability | What it provides |
| --- | --- |
| Source graph | Symbols, imports, calls, UI entry points, HTTP routes, data structures, tests and documented decisions |
| Navigation | Focused source excerpts, Python import and SCIP navigation; conservative refusal for ambiguous references |
| Incremental indexing | Update with eligible cached facts, force a full rebuild, check freshness; read Markdown and HTML maps |
| Handoff | Task plans, saved review, checkpoints, revision-linked local check receipts and strict handoff validation |
| Analysis | Advisory change/coverage plans, scoped knowledge, federation and comparison of observed behavior |
| Local-first | Structural operation without a hosted model, optional local semantic search and enrichment |

### Example use cases

- **Onboard into an unfamiliar codebase.** Ask which route handles an action, which functions and tests are connected, and where the evidence is located.
- **Review a change.** Record the intended scope, compare actual source changes, update the map and explicitly run the relevant trusted checks.
- **Resume another agent's task.** Read the saved plan, checkpoint and evidence, then distinguish confirmed work from remaining checks.

## Quick start: build a code map without a model

Python 3.10+ and a disposable project copy. First-time dependency and parser installation may need network access. Install dependencies from source; optionally build a local wheel for MCP configuration.

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[tokens,scip]"
$root = Join-Path $env:TEMP ("map-pr-ai-demo-" + [guid]::NewGuid().ToString("N"))
Copy-Item -Recurse examples\onboarding $root
.\.venv\Scripts\python.exe map.py version
.\.venv\Scripts\python.exe map.py setup --root $root --no-models
.\.venv\Scripts\python.exe map.py call --root $root --no-models agent_start --max-tokens 768
```

The [synthetic cart project](examples/onboarding/) contains a small function, tests and a documented contract: prices are integer kopecks, the empty cart totals zero, and items priced at 19 and 30 total 49. Ask the agent to locate the calculation, the decision behind it and the checks that support it. Read the actual source before editing; finding a test does not mean it passed.

After a change, update that same disposable copy:

```powershell
.\.venv\Scripts\python.exe map.py update --root $root --no-models
```

[Full Windows quick start, Linux/macOS notes and MCP client configuration](docs/QUICKSTART.md). Windows and Linux clean-wheel scenarios were checked; macOS and real IDE-client qualification remain open.

## How MCP and engineering memory fit together

Configure an MCP client to start the local stdio server with your selected project root. The [quick start](docs/QUICKSTART.md#mcp-configuration) shows how to generate configuration from an exact local wheel or use the installed executable.

The intended agent workflow is:

1. Start with `agent_start` and inspect the existing task, source and current revision.
2. Before editing, save the task and approved checks using `task_prepare`.
3. Review changes with `change_review` and update the index.
4. Explicitly execute trusted local checks using `run-check`; inspect `rerun-plan` and actual receipts.
5. Save `checkpoint-task` and validate `handoff-bundle --strict` before passing work to a fresh session.

See the [current workflow instructions](docs/QUICKSTART.md#working-with-a-live-map). A checkpoint or an advisory regression plan is not a successful test or independent attestation.

## Architecture

Source files, documentation, tests and Git state feed language extraction and relationship resolution. The resulting graph supports source lookup, code navigation, freshness checks and Markdown/HTML maps. A separate local record of tasks, decisions and observations supplies engineering memory. MCP and CLI expose the graph and task context to the agent.

Optional local model or embedding connections can enrich retrieval; they do not establish structural truth. Supported language and framework relationships vary, and dynamic calls can remain unresolved.

[Architecture reference](docs/ARCHITECTURE.md) · [Module map](docs/MODULES.md) · [Synthetic examples](docs/EXAMPLES.md). These include earlier-version reference material; use the current quick start for invocation.

## Project map: where to look

| When you need to… | Start here |
| --- | --- |
| Connect a client or make the first map | [Quick start](docs/QUICKSTART.md) |
| Trace how extraction, graph maintenance and MCP fit together | [Architecture](docs/ARCHITECTURE.md), [module map](docs/MODULES.md) |
| Plan, verify or hand off a task | [Current workflow](docs/QUICKSTART.md#working-with-a-live-map), [workflow reference](docs/AGENT-WORKFLOW.md) |
| Understand a decision and its check | [Synthetic cart decision record](examples/onboarding/docs/DECISIONS.md), [source](examples/onboarding/src/cart.py), [test](examples/onboarding/tests/test_cart.py) |
| Check release status, caveats or privacy | [RC8 notes](docs/releases/1.0.0-rc8.en.md), [benchmarks](docs/BENCHMARKS.md), [security](SECURITY.md) |

The decision note is a small ADR-style example. It records why the cart starts summing at zero and the expected empty and non-empty cases. The source and test are linked separately; prefer current source and observed checks over historical architecture descriptions. No complete ADR catalogue is claimed.

### A local context snapshot

After the disposable-project quick start above, save the bounded orientation response outside the project for a fresh local session:

```powershell
$snapshot = Join-Path $env:TEMP ("map-context-" + [guid]::NewGuid().ToString("N") + ".txt")
.\.venv\Scripts\python.exe map.py call --root $root --no-models agent_start --max-tokens 768 |
    Set-Content -Encoding utf8 $snapshot
```

Check the command's exit status and read the output; an orientation snapshot is not a complete code archive or evidence of successful checks. Use checkpoint and handoff commands for task continuity. If a separate static code bundle is needed, [Repomix](https://repomix.com/guide/) is an optional local tool: use a clean, authorized checkout, include only relevant files, inspect for secrets and private material, and keep the result local. Do not publish a full repository dump or upload private context.

The [llms.txt](llms.txt) is a curated guide to public documentation, based on the [llms.txt proposal](https://llmstxt.org/), not an indexing or ranking guarantee.

## Observations and limits

Structural maps have been produced for 29 third-party repositories, including Aider, GitNexus, Serena and SCIP. Semantic enrichment is a separate step. This demonstrates practical indexing scale, not measured superiority or validated accuracy across all repositories. [Earlier benchmark history](docs/BENCHMARKS.md) is not RC6 acceptance evidence.

The final tested RC8 code passed local Windows/Linux regression, installation, recovery and sustained concurrency checks. The [green baseline CI run](https://github.com/renesjelen/MAP_PR_AI/actions/runs/53159266808) belongs to its earlier revision; the live workflow badge shows current hosted status. Check execution is explicit; local receipts are not independent attestations and arbitrary commands are not sandboxed. Large-project local edit latency increased in paired measurements; see the [verification report](docs/releases/1.0.0-rc8.en.md). Independent agent comparisons, real IDE clients, macOS and native redistribution remain open.

## FAQ

### Is MAP_PR_AI a coding agent or an MCP server?
It is an MCP server and CLI that supplies code navigation and project context. Your coding agent remains responsible for decisions, edits and verification.

### Can it run without an API key or GPU?
Structural operation can run locally with models disabled using `--no-models`. Dependencies and grammars may need initial downloads. Semantic enrichment is optional; review its endpoints before enabling it.

### Does the graph update when source code changes?
Use `map.py update`. The current implementation can reuse eligible cached facts; `--full` forces a full build. Confirm freshness rather than relying on an old map. Update costs and coverage depend on the project.

### What languages does it understand?
It includes Python and BSL support, Tree-sitter language extraction, selected framework adapters and SCIP import. Supported relationships and precision vary by parser, language and framework. It cannot resolve every dynamic call.

### Does this guarantee fewer tokens or correct code?
No. Bounded context may help the agent avoid unnecessary reading, but earlier experiments had mixed costs and outcomes. Compare the same task and model under a controlled protocol.

### Is private source sent to the cloud?
Core indexing and navigation are local. Optional services, grammar downloads and client tools can involve network access. Keep generated graphs, session imports and task records private. Run only trusted commands with ordinary user permissions; the project does not sandbox arbitrary commands. See [security and privacy](SECURITY.md).

## Documentation

- [Current release and limits](docs/releases/1.0.0-rc8.en.md)
- [Agent workflow](docs/AGENT-WORKFLOW.md), [architecture](docs/ARCHITECTURE.md), [examples](docs/EXAMPLES.md) (earlier-version reference; see current quick start for commands)
- [Project history](docs/HISTORY.md), [engineering journal](https://patola.ru/journal/ai-code-map-bsl-atlas-to-spannercg)
- [Changelog](CHANGELOG.md), [security](SECURITY.md), [contribution guide](CONTRIBUTING.md)
- [Code of conduct](CODE_OF_CONDUCT.md), [citation metadata](CITATION.cff)

MAP_PR_AI grew out of work with 1C/BSL, DepMap and [SKKKK](https://github.com/renesjelen/SKKKK). Related approaches include [Google SpannerCG](https://github.com/cloudspannerecosystem/spannercg) and [CodeGraph](https://github.com/colbymchenry/codegraph); there is no controlled superiority claim.

Project-authored source is MIT. Third-party components retain their [notices](THIRD_PARTY_NOTICES.md). This preview excludes native executables, precompiled grammars, bundled runtime, tokenizer cache, model weights, real project indexes and private work logs. The previously published G6 viewer asset and its license are retained unchanged. Portable binaries are deferred until redistribution review.
