# Continuation reports · preview

Run from the tool folder with a separate indexed project as ROOT. Use trusted local projects only.
No service, hook or transcript collector is installed. These commands do not run checks.

- When more than five symbols share an exact label, task_context packs qualified names under max_tokens. Focus on a path or use focus=test for test doubles. Test classification is a filename heuristic. Use search with kind=symbol and limit=100 or narrow the path for omitted rows.
- python map.py explain-line --root ROOT --path app.py --line 4
  reports a committed line and possible tasks whose plans requested that path and whose latest handoff matches the current file digest. These are file-level candidates, never proof of authorship or intent. Read task_resume for the selected task. Changed files are withheld.
- python map.py rerun-plan --root ROOT --task fix
  lists changed declared inputs and the last two validated registered results for the same contract if retained. Local file modification time orders prior records. A transition is historical. Check current_status and rerun_required separately.
- python map.py ts-links --root ROOT --index path/to/index.scip
  needs the scip extra. The report maps TypeScript references to unique local definitions by SCIP identity, path, one-based line and name. incoming contains zero-based indices into references. Columns are zero-based in the stated SCIP position encoding. Documents must match the indexed sources. If no text is embedded, freshness of the external index cannot be verified. Treat every match as advisory. No call edges are inserted. Missing or ambiguous definitions remain unresolved.
- python map.py takeover-pair --root ROOT --left left.json --right right.json
  reads two project-relative JSON files. Use the same starting snapshot, task, model, budget and list of known files, with different condition names. The experiment runner supplies these records. Include setup and update costs as map events. Every non-finish event counts as one tool call. Edits supply different source digests for a meaningful change. Steps start at one. Tokens include input and output, delta is right minus left. Reported outcomes are not independent acceptance.

Example of one side of a pair

```json
{
  "checkpoint": "snapshot-id", "task": "fix", "model": "same-model",
  "budget": 1500, "condition": "map", "known_files": ["app.py"],
  "events": [
    {"kind":"map", "ms":20, "input_tokens":12, "output_tokens":30},
    {"kind":"read", "path":"app.py", "ms":5, "input_tokens":5, "output_tokens":80},
    {"kind":"check", "passed":false, "ms":100, "input_tokens":5, "output_tokens":6},
    {"kind":"edit", "before":"old", "after":"new", "ms":10, "input_tokens":8, "output_tokens":20},
    {"kind":"finish", "success":true, "ms":0, "input_tokens":0, "output_tokens":0}
  ]
}
```

Design references include Aider repo map ranking, Entire CLI attribution, Agentcheckpoint verification, agent-handoff-debt lifecycle events and Ariadne Graph mixed-index navigation. These are local implementations with no additional runtime dependency on those projects.
