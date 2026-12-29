# Quick start — MAP_PR_AI on Windows

[Русский](QUICKSTART.ru.md) · [Docs](README.md)

## 1. Prepare the source checkout

Use a regular Windows PowerShell, Python 3.10+ and Git. No administrator privileges are required for an ordinary source checkout. From the repository directory:

```powershell
py -3.10 -m venv .venv
$py = Resolve-Path .venv\Scripts\python.exe
& $py -m pip install -e ".[tokens]"
& $py -m projectmap version
```

This installs the Python dependencies; initial grammar downloads require network access. The portable Windows distribution is separate, not included. Other platforms have not undergone full validation.

## 2. Explore a disposable demo

```powershell
$root = Join-Path $env:TEMP ("map-pr-ai-demo-" + [guid]::NewGuid().ToString("N"))
Copy-Item -Recurse examples\onboarding $root
& $py map.py setup --root $root
& $py map.py call --root $root agent_start --max-tokens 768
& $py map.py call --root $root task_context --query "Where is the cart total computed?"
& $py map.py verify --root $root
Start-Process (Join-Path $root ".projectmap\out\map.html")
```

Setup creates or uses the project configuration and updates generated artifacts in the target directory. Only use a trusted, isolated test project first; review exclusions before indexing private source. Do not commit generated indexes.

## 3. Connect the agent

```powershell
& $py map.py mcp-config --root $root
```

Copy the printed TOML or JSON for your client. It contains local paths and the command running MCP over stdio. Do not share that generated configuration publicly. The optional automatic install flag changes the target's client configuration: inspect before opting in. MCP is not required for CLI use.

## 4. Work with source evidence

Start with `agent_start`, narrow the question with `task_context`, then use precise symbols and source positions. For a known call, request `get_symbol_source` with `query` and `at` (1-based call line). If no unique target can be established, inspect the source manually. Before edits, preserve the current graph baseline; inspect changes before updating it. Run the project's tests yourself and record the results separately.

## Troubleshooting

| Symptom | Action |
|---|---|
| Cannot find projectmap | Verify the checkout directory and virtual environment; reinstall editable package |
| Missing grammar | Check connectivity and parser cache; missing parser may leave only file-level evidence |
| No hosted LLM or Ollama | Structural navigation still works; do not enable optional semantic model unless configured |
| Missing or stale map | Check target and exclusions; compare changes before rebuilding; then run update and verify |
| Unresolved name | Give the exact path and position; ambiguity is not permission to change a guessed target |

See [workflow](AGENT-WORKFLOW.md), [examples](EXAMPLES.md), and [security](../SECURITY.md).
