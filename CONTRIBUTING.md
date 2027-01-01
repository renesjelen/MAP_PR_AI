> RC8 Public Preview: for the current source distribution, evidence boundary and limits, see [release notes](docs/releases/1.0.0-rc8.en.md). Earlier release-specific observations below remain historical.

# Contributing to MAP_PR_AI

[Русский](CONTRIBUTING.ru.md) · [MIT](LICENSE)

Thank you for helping improve local code intelligence. The project is experimental.

1. Open a focused issue with a minimal synthetic repro and exact version; no private source, paths or model history.
2. Work in a separate branch. Keep parser, graph, protocol, UI and documentation changes scoped. Do not modify previous experimental results.
3. Add a regression test that fails before the change. Where dynamic resolution is ambiguous, test refusal as well as successful navigation.
4. Run:
   ```powershell
   python -m pip install -e ".[tokens]" pytest
   python -m pytest -q tests
   ```
   Use a project-local grammar cache, leave TIKTOKEN_CACHE_DIR unset for the baseline fallback-counter tests, and run any extra exact-tokenizer tests separately.
5. Review the diff, describe evidence, report all failed/skipped checks and update EN/RU docs as appropriate. Do not claim a new behavior works just because a graph edge exists.
6. For releases, keep source-only distributions separate from bundled grammar/runtime/model components. Check all notices, history, tests and reproducible benchmark protocols. A public release requires the owner's approval.

See [module index](docs/MODULES.md), [verification baseline](docs/VERIFICATION-0.19.0.md), [security](SECURITY.md) and [release checklist](RELEASE-PREPARATION.md).
