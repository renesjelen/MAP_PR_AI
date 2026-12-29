# Benchmark protocol and current evidence

## Existing experiments

All figures below are author-run, scoped to the named test series. Do not compare them with figures from other products as if they were measured on the same task.

| Series | Baseline | Candidate | Limitations |
|---|---:|---:|---|
| 0.13.0 architecture reconstruction | 5 groups, 0/22 exact | 26 groups, 18/22 exact | 789 files in one SKKKK snapshot; rules were refined on the same repository |
| 0.16.0, 8 code questions | 5/8; 38,158 tokens | 8/8; 39,833 tokens | Accuracy improved; tokens increased |
| 0.17.1, 16 questions × 2 runs | 22/32; 132,308 tokens | 28/32; 80,882 tokens with client filter | Five modes, 160 dialogues; a separate subset of new questions did not improve over 0.16 |
| 0.19.0, exact Python call target sets | 11/21 | 21/21 | Controlled fixtures, not arbitrary dynamic Python |
| 0.19.0, autonomous Qwen 27B | 8/20; 52,306 tokens | 10/20; 39,844 tokens | Prior candidate 0.18.0 against 0.19.0; 0/6 correct refusals in new autonomous mode |
| 0.19.0, supplied call position and prepared context | — | 20/20; 3,592 tokens | Changed workflow, not an apples-to-apples speedup |

Candidate 0.19.0 passed 484 automated tests in its packaged Windows environment. The full public benchmark fixtures and runner are **not yet released**.

## Planned independent comparison

Compare baseline file search/reading, MAP_PR_AI, [CodeGraph](https://github.com/colbymchenry/codegraph), [SpannerCG](https://github.com/cloudspannerecosystem/spannercg), [GitNexus](https://github.com/abhigyanpatwari/GitNexus), [Codebase Memory MCP](https://github.com/DeusData/codebase-memory-mcp), and [Code Memory](https://github.com/keweixin/code-memory). Include [Context Graph Hub](https://github.com/altikva/cgh) for shared memory/continuity. Where an adapter, runtime or language is unsupported, report NOT RUN or NOT SUPPORTED; never convert that into zero accuracy.

1. Pin tool and repository revisions, model and settings; publish the exact questions, ground truth, prompts, permitted tools, timeouts and scoring rules.
2. Use public repositories and synthetic fixtures, plus a separate held-out set. Include multiple languages, aliases, conditional imports, dynamic calls, route-to-storage paths, and ambiguous/absent targets.
3. Separate deterministic graph resolution from agent retrieval and answer quality. Count exact answers, partial answers, correct abstentions, false certainty and evidence-line coverage.
4. Record input/output tokens, tool calls, time to answer, cold index wall time, index size, peak RAM and update cost. Separate indexing from online queries; include warm and cold runs.
5. Exercise multiple-agent handoffs without access to earlier conversations. Evaluate whether the next agent can recognize stale evidence and resume safely.
6. Exercise behavior transfer on separate programs with equal visible first responses but an intentionally divergent second result after reopening SQLite. Check persistent data, errors, repeat calls and side effects.
7. Report medians and dispersion across repeats and publish unsuccessful cases. No aggregate ranking until protocols are identical.

Do not upload real company repositories, telemetry or meeting transcripts. Use explicitly synthetic examples and public code with pinned revisions.
