# Quick start — 1.0.0-rc7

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
$wheel = (Resolve-Path .\dist\projectmap-1.0.0rc7-py3-none-any.whl).Path
.\.venv\Scripts\python.exe map.py mcp-config --root $root --no-models --uvx-from $wheel
```

The generated configuration uses uvx and that exact local wheel; install uv separately and keep the wheel immutable. Alternatively, configure the local stdio server with the venv's absolute map-pr-ai executable and arguments ["mcp","--root","<absolute project path>","--no-models"]. Review the configuration before adding it. Client settings, history import and local models are explicit opt-ins. The separate client/ wrapper targets a portable runtime and is included as source only.

## Working with a live map

1. Start with agent_start; resume existing work by task ID.
2. Before editing, save task_prepare with the relevant scope and check IDs/approved commands.
3. Save change_review before updating the index; confirm evidence against actual source.
4. Explicitly run trusted commands through run-check; inspect rerun-plan and actual results.
5. Save checkpoint-task; inspect handoff-bundle and validate with --strict. A checkpoint is not a successful test or independent attestation.

[RC7 release notes](releases/1.0.0-rc7.en.md).
