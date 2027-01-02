# Release preparation — current RC8 source preview

See [RC8 verification and known limits](docs/releases/1.0.0-rc8.en.md) for the developer-tested source, local Windows/Linux regressions, sustained load, performance tradeoffs and qualification boundaries.

- [x] Owner authorized public source update on existing main, with MIT notices preserved.
- [x] Developer source/wheel checks, recovery and offline controls on Windows and Linux.
- [x] Keep private session data, real indexes, runtime binaries, native grammars, tokenizer cache and model weights out of the public tree.
- [ ] Hosted CI for this update (see [live workflow](https://github.com/renesjelen/MAP_PR_AI/actions/workflows/checks.yml)).
- [ ] Independent release decision; macOS / real IDE-agent qualification; closed comparative trials.
- [ ] Third-party native redistribution permission before public portable packaging.

This is not a stable 1.0 release or a claim that the map always reduces time, tokens, or errors. Previous milestone documents remain in [release history](docs/releases/).
