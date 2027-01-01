# Quick start — 1.0.0-rc8

Source distribution; Python 3.10+. Start on a disposable project copy, with models disabled. Parser acquisition may need network access.

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[tokens,scip]"
$root = Join-Path $env:TEMP ("map-pr-ai-demo-" + [guid]::NewGuid().ToString("N"))
Copy-Item -Recurse examples\onboarding $root
.\.venv\Scripts\python.exe map.py version
.\.venv\Scripts\python.exe map.py setup --root $root --no-models
.\.venv\Scripts\python.exe map.py call --root $root --no-models agent_start --max-tokens 768
```

For Linux/macOS, substitute the virtual environment's bin/python and shell commands. Full clean-platform qualification remains open.

## MCP configuration

Build a local wheel and generate the configuration for your client.

```powershell
.\.venv\Scripts\python.exe -m pip wheel --no-deps . -w dist
$wheel = (Resolve-Path .\dist\projectmap-1.0.0rc8-py3-none-any.whl).Path
.\.venv\Scripts\python.exe map.py mcp-config --root $root --no-models --uvx-from $wheel
```

The generated configuration uses uvx and that exact local wheel; install uv separately and keep the wheel immutable. Alternatively, configure the local stdio server with the venv's absolute map-pr-ai executable and arguments ["mcp","--root","<absolute project path>","--no-models"]. Review the configuration before adding it. Client settings, history import and local models are explicit opt-ins. The separate client/ wrapper targets a portable runtime and is included as source only.

## Working with a live map

1. Start with agent_start; resume existing work by task ID.
2. Before editing, save task_prepare with the relevant scope and check IDs/approved commands.
3. Save change_review before updating the index; confirm evidence against actual source.
4. Explicitly run trusted commands through run-check; inspect rerun-plan and actual results.
5. Save checkpoint-task; inspect handoff-bundle and validate with --strict. A checkpoint is not a successful test or independent attestation.

[RC8 release notes](releases/1.0.0-rc8.en.md).

## Local model enrichment and interruption recovery

Inspect existing cache progress without loading LM Studio, Ollama or rewriting maps:

```powershell
python map.py enrichment-status --workspace "D:\projects"
python map.py enrichment-status --root $root --exact
```

The quick report counts matching symbol IDs and validates cache shape; `--exact` checks saved source and prompt fingerprints against the graph. A legacy graph does not establish a fresh RC8 source inventory. A cached model revision is not revalidated offline. The neighbors layer counts only functions with eligible call neighbors.

For an old or unverified graph, first run `python map.py update --root $root --no-models`. This upgrades the structural map once; original summary caches are retained and only matching fingerprints are reused. After starting the explicitly configured local model in LM Studio, use:

```powershell
python map.py enrich --root $root
```

This command resumes missing or changed summaries on a verified graph, with progress and durable bounded checkpoints. It does not rebuild the graph or invoke the model autonomously in the background. A changed model revision, damaged cache, incomplete primary update, or active release scope blocks resume. A nonzero exit indicates interrupted, incomplete or blocked enrichment. Use the status command to inspect progress before continuing.
Use `enrich --root $root --max-items 200` for a bounded run: at most 200 newly selected symbols across the configured layers, with up to one retry per symbol, then an explicit partial result if more remain. By default implementation paths are considered before tests, generated files and vendor code, using a path heuristic only. `--order graph` retains graph order. No structural nodes or already valid cached descriptions are dropped by this ordering.