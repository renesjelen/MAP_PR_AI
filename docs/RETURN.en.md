# Return to work

[Русский](../RETURN.md)

Use MCP `agent_start` with `{"mode":"return","max_tokens":512}` at startup or after losing working context. Select the explicit `task` if multiple tasks exist. Use ordinary `agent_start(max_tokens=768)` for scoped projects; return mode cannot broaden scope. Inspect `state`, `maintenance`, `omitted` and proof before acting. `verification_required` means the index is unverified, not that any work is completed. Exact annotation fingerprints are checked without model requests; skip is only an annotation-cache state, never evidence of a live worker or correctness of generated prose.

Pass `since` only if you retain the exact previous answer. An unchanged view reuses that answer; apply changed `sections` and `removed` to a delta and replace `state` and receipt. After losing the previous answer request a new view without `since`. `bytes` is a fallback unit, not tokens.

Before pausing or finishing a significant stage, explicitly save task progress:

```powershell
map-pr-ai call --root J:/MyProject agent_handoff --task TASK --save --summary "Implementation edited; checks not run" --next "Run the approved check"
```

A handoff is advisory; use the existing task plan, review, check, checkpoint and strict handoff proof flow. Never store secrets or assume that unsaved chat context can be recovered.

## Optional local Codex lifecycle hooks

Use the [project-local hook configuration example](../RETURN.md#локальный-codex-опциональные-хуки-проекта), replacing the Python executable and root with the approved paths. Review and trust the definitions in Codex (`/hooks`). The `SessionStart` hook returns a bounded local snapshot at startup, resume, clear, compact or fork. `UserPromptSubmit` requests a new snapshot on first use or after the configured idle interval (default 300 seconds). It does not assert that idle time equals context loss. Recent activity produces no additional snapshot. The hook stores only a hashed session ID and last activity time in the private project directory, does not ingest transcripts, never automatically runs tasks or models, and never uses an old receipt when the previous model context cannot be proven. On timeout it returns an advisory warning. The tool does not update maps, run tests or accept releases automatically.

Local project hooks do not automatically run in personal Dot or cloud orchestration. Use the same MCP call or the offline CLI fallback (`map-pr-ai call --root ... --offline --no-models agent_start --mode return --max-tokens 512`) and project guidance on those surfaces. No installation of a hook should bypass the client's normal trust review.
