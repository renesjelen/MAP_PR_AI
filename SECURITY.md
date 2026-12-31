> RC6 Public Preview: for the current source distribution, evidence boundary and limits, see [release notes](docs/releases/1.0.0-rc6.en.md). Earlier release-specific observations below remain historical.

# Security and privacy

Project files, index databases, generated graphs, chat/session imports, local paths and project memory can contain confidential material. Keep them out of source control unless they are demonstrably synthetic examples.

- The source preparation repository intentionally excludes the live `.projectmap/` directory, private session records, credentials, real project indexes, runtime binaries and grammar caches.
- Source indexing and core navigation are local. Optional embedding/model connections, first-time grammar downloads, Git operations and external client tools can involve network services. Review their endpoints and configuration.
- Treat generated relationships and model summaries as untrusted until checked against current source. A graph may be incomplete or stale. A found test is not a recorded successful run.
- MCP and command-line setup may write local configuration or install hooks if explicitly enabled. Review proposed changes and retain existing user-owned config.
- History/Codex ingestion is opt-in. Do not commit generated session files or private terms.

Before a public release, perform a complete provenance, dependency and notice audit; exercise the clean installation; run the secret scanner against tracked files and history. Report suspected security issues privately to the repository owner, without uploading reproductions containing customer data.
