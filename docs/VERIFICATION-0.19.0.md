# Verification of the 0.19.0 source baseline

Date: 2026-12-30. Candidate source was staged from the tested separate
0.19.0 Windows package. No change was made to the active installation
or the product portal.

## Local validation

- All 90 files under projectmap/ (including the viewer and vendor notice) and all 43 files under tests/ are byte-identical to the packaged candidate. Git attributes preserve the original bytes and line endings.
- First commit: 238 tracked files, all checked against the Git staged blob hashes. No root project index, private session folder, native runtime binaries, grammar cache, model weights, database, credential-shaped strings or known private production paths were detected by the targeted scan. This is not a comprehensive third-party security audit.
- Full corrected automated run, on an independent copy of the clean repository with separately copied existing Windows Python 3.10.9 runtime and grammar cache: **484 passed in 134.55s**. Only package tests were collected. The first run with globally overridden grammar/tokenizer cache variables had 2 environment-dependent failures; both passed after restoring the expected defaults, and the complete corrected run passed.
- Quick-start smoke on a copy of the synthetic onboarding example: setup, agent_start, task_context, mcp-config all exited 0; returned cart context and produced a standalone viewer.
- Offline source wheel build succeeded (projectmap-0.19.0-py3-none-any.whl, 679,006 bytes, SHA-256 665062bc370083486e741c4b7bf87d507772102df9e7c99855770e2e95608820). Verified required CLI/MCP/viewer files and G6 license notice; no index or runtime was packaged. The wheel is a local verification artifact, not published.
- The GitHub CI workflow is prepared for manual/PR execution, but it has not yet been run on a hosted runner.

## Release boundary

This establishes the clean source baseline, **not** a fresh install on an unrelated machine, independent agent benchmark, exhaustive license review, Linux/macOS qualification or public 0.20 release. Those checks remain open. No benchmark superiority claim is made.
