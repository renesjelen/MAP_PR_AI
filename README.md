# MAP_PR_AI — Local MCP Code Graph and Engineering Memory for AI Agents

> [!NOTE]
> **Engineering case study (Russian):** [AI agent context memory and MAP_PR_AI](https://patola.ru/journal/ai-agent-context-memory-six-days). The memory experiment, project maps, revision-bound evidence and the measured limits of the approach.

[Русская версия](README.ru.md) · [Quick start](docs/QUICKSTART.md) · [RC8 notes](docs/releases/1.0.0-rc8.en.md) · [AI reading guide](llms.txt) · [MIT](LICENSE)

MAP_PR_AI is a local-first Model Context Protocol (MCP) server and command-line tool that builds a code graph and maintains project context for AI coding agents. It helps an agent navigate an existing repository, inspect source evidence, track a planned change and hand unfinished work to another session without relying solely on conversation history. It is not a coding agent, hosted service or guarantee of correct generated code.

**1.0.0-rc8 · Public Preview · main source snapshot.** Independent acceptance is incomplete. See the [RC8 release notes](docs/releases/1.0.0-rc8.en.md) for what was verified and what remains open. The previous tagged RC6 remains historical.

RC7 introduced [continuation and navigation reports](docs/CONTINUATION.md) provide budgeted ambiguous-symbol results, line-to-commit lookup, check-history comparisons, declared run comparisons and advisory TypeScript SCIP references.

RC8 adds model-free enrichment inventory and bounded resume, symbol-level impact witnesses with source anchors, indexed exact-name lookup and optional observed-test rerun priorities. [Examples and evidence](docs/REUSE-PATTERNS.md).

![MAP_PR_AI: source graph, verified context, engineering memory](docs/assets/project-map.svg)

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

[Full Windows quick start, Linux/macOS notes and MCP client configuration](docs/QUICKSTART.md). Fresh-platform qualification remains open.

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

The full local candidate was checked against its file manifest; the public source release is a reviewed subset. The [public CI run](https://github.com/renesjelen/MAP_PR_AI/actions/runs/53058803267) did not pass. Full regression qualification and independent version-1.0 acceptance are **not completed**. Check execution is explicit; local receipts are not independent attestations and arbitrary commands are not sandboxed. Platform qualification, process-tree termination, runtime ACLs, dynamic-language resolution and measured agent benefit remain open.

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
