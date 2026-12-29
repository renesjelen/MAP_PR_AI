# Release-preparation checklist

- [x] Isolated private repository; source snapshot separated from production, portable runtime, and private project state.
- [ ] Verify first source install on a clean Windows machine. Compare with the packaged 0.19.0 test result.
- [ ] Review all third-party dependencies and redistribution notices (including bundled G6 and platform grammar/runtime artifacts).
- [ ] Verify no secrets, real project content, or private agent transcripts exist in the staged history.
- [ ] Finalize project name, English documentation, versioning, and public license statement with the owner.
- [ ] Complete planned 0.20 work in a separate branch/candidate; do not overwrite the active instrument.
- [ ] Publish reproducible, pinned tasks with accuracy, abstention, tokens, tool calls, time, and index costs. Include CodeGraph, GitNexus, Code Memory and Codebase Memory MCP with the same model, repository snapshot and scoring.
- [ ] Exercise independent agent task handoffs and behavior-transfer scenarios.
- [ ] Owner approval before making this repository public or distributing binary bundles.

## Candidate status

The 0.19.0 candidate is the private baseline; no public claim of superiority over other tools. A planned 0.20 alpha is a useful milestone, not a promise of production readiness.
