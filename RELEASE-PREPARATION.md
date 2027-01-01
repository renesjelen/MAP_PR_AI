> RC7 Public Preview: for the current source distribution, evidence boundary and limits, see [release notes](docs/releases/1.0.0-rc7.en.md). Earlier release-specific observations below remain historical.

# Release-preparation checklist

- [x] Isolated private repository; source snapshot separated from production, portable runtime, and private project state.
- [x] Repeat the 484 package tests on an isolated clean source copy with the copied, known runtime; verify quick-start and offline wheel build.
- [ ] Verify first source install on an unrelated clean Windows machine and hosted CI.
- [ ] Review all third-party dependencies and redistribution notices (including bundled G6 and platform grammar/runtime artifacts).
- [x] Exclude private-session directories, real indexes, credentials and binary runtimes; run targeted indicator and staged-byte checks on the baseline.
- [ ] Complete the final full-history secret and content review before public visibility.
- [x] Owner confirmed MIT for project-authored code on 2026-12-30; retain third-party notices.
- [ ] Finalize project name, English documentation and versioning before public release.
- [ ] Complete planned 0.20 work in a separate branch/candidate; do not overwrite the active instrument.
- [ ] Publish reproducible, pinned tasks with accuracy, abstention, tokens, tool calls, time, and index costs. Include CodeGraph, GitNexus, Code Memory and Codebase Memory MCP with the same model, repository snapshot and scoring.
- [ ] Exercise independent agent task handoffs and behavior-transfer scenarios.
- [ ] Owner approval before making this repository public or distributing binary bundles.

## Candidate status

The 0.19.0 candidate is the private baseline; no public claim of superiority over other tools. A planned 0.20 alpha is a useful milestone, not a promise of production readiness.
