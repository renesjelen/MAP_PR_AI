# Continuation reports · preview

Run from the tool folder with a separate indexed project as ROOT. Use trusted local projects only.
No service, hook or transcript collector is installed. These commands do not run checks.

- When more than five symbols share an exact label, task_context packs qualified names under max_tokens. Focus on a path or use focus=test for test doubles. Test classification is a filename heuristic. Use search with kind=symbol and limit=100 or narrow the path for omitted rows.
- python map.py explain-line --root ROOT --path app.py --line 4
  reports a committed line and possible tasks whose plans requested that path and whose latest handoff matches the current file digest. These are file-level candidates, never proof of authorship or intent. Read task_resume for the selected task. Changed files are withheld.
- python map.py rerun-plan --root ROOT --task fix
  lists changed declared inputs and the last two validated registered results for the same contract if retained. Only previous committed evidence indexes (digest-verified archives) and matching verified receipts qualify. Local receipt modification time orders prior records. A transition is historical. Check current_status and rerun_required separately.
- python map.py ts-links --root ROOT --index path/to/index.scip
  needs the scip extra. The report maps TypeScript references to unique local definitions by SCIP identity, path, one-based line and name. incoming contains zero-based indices into references. Columns are zero-based in the stated SCIP position encoding. Documents must match the indexed sources. Empty ranges are not references. If no text is embedded, freshness of the external index cannot be verified; the report marks source and definition text matches separately. Treat every match as advisory. No call edges are inserted. Missing or ambiguous definitions remain unresolved.
- python map.py takeover-pair --root ROOT --left left.json --right right.json
  reads two project-relative JSON files. Use the same starting snapshot, task, model, budget and list of known files, with distinct non-empty condition names and unique non-empty known paths. The experiment runner supplies these records. Include setup and update costs as map events. Every non-finish event counts as one tool call. Edits supply different source digests for a meaningful change. Steps start at one. Tokens include input and output, delta is right minus left. Reported outcomes are not independent acceptance.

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

## Design references (reviewed revisions)

- [Aider](https://github.com/Aider-AI/aider/tree/5dc9490bb35f9729ef2c95d00a19ccd30c26339c): repo-map context budget and adaptive selection.
- [Entire CLI](https://github.com/entireio/cli/tree/dfdbf256aea331ffe43e6c7f5899f2e0cb8348ce): history and line attribution.
- [Agentcheckpoint](https://github.com/hwl668/Agentcheckpoint/tree/25726feb74f02850d7e2313521d8eeaeae674983): checkpoint and verification history.
- [agent-handoff-debt](https://github.com/anjilab/agent-handoff-debt/tree/7ae51d0b8e9d0d85c4326dc7eab4bcd9de560e78): controlled comparison of continuation costs.
- [Ariadne Graph](https://github.com/KushagraLabs/ariadne-graph/tree/a9367d8d6f7c61954b78e64a6c16b44313ad2d2b): mixed-index navigation.

These are design references, not bundled dependencies. The mechanism boundaries above are specific to MAP_PR_AI.


## External semantic observations (local, opt-in)

Call `structured_report` once with `sites`, then supply an `observations_json` JSON string in a second call. The legacy array of line-level declarations still works. For LSP adapters use `projectmap.lsp-observations.v2`: `provider` (`name`, `version`), `graph_revision` copied from the report, `index_digest` (SHA-256 of the supplied observation/index artifact), `encoding` (`utf-8`, `utf-16`, `utf-32`), `documents` and `observations`. A document entry is `{uri,text_digest,version,saved}`; URI is a local file URI, digest is SHA-256 of the normalized, indexed text, version an integer and saved a Boolean. Each observation has `claim_id`, `input_digest` from that report, `uri`, LSP `position`, `available`, `definitions`, `references`, `diagnostics`. Definitions may be a Location or LocationLink. References and diagnostics are advisory only, and diagnostic message text is not returned. Coordinates are zero-based, half-open; split codepoints, unsaved/stale documents, ambiguous target ranges and closed locations are refused. Provider name/version and index digest are *caller declarations*, not trusted attestations. No language server is launched by this endpoint. A caller must supply real observations collected independently from a trusted server; a match does not establish execution or promote an unproven call. A failed provider leaves the local report available in navigate mode with a warning; verify mode rejects the external comparison.

SCIP call results include a separate provider index/revision, source and destination document digests, exact occurrence ranges, declaration relation and native/observed/advisory binding basis. The TypeScript reference projection records both source and definition coordinates and digests, plus the index snapshot. It remains advisory; it does not create Python or TypeScript call edges.

TypeScript mixed-index navigation (ts-links) also returns reference_id, outgoing/incoming row indexes, and outgoing_ids/incoming_ids over one canonical projection. When the local grammar is already available, an exact token span is checked against syntax; strings, comments and definition positions are excluded as references. Direct named relative imports, explicit named reexports and plain function declarations can recover missing references from saved source. A conflicting provider result is withheld, not replaced by a guessed exact target. Unsupported cases (dynamic receiver/property calls, uncertain shadowing, ambiguous paths, unsupported aliases, parser unavailable) remain advisory or unresolved. No TS project code or compiler plugins run. index_document_coverage distinguishes partial index coverage from matching embedded source, and local_coverage reports the local parsing budget/coverage. These are navigation candidates, never proof of runtime calls. Existing incoming indices and SCIP position encoding are preserved.

## Narrow source dataflow for Python/FastAPI

Use process_map with arguments {"query":"POST /orders","mode":"dataflow","field":"payload.amount","limit":10}. Build or refresh the ordinary project map first. The route and saved input parameter/attribute must be explicit, unambiguous and directly defined by a literal HTTP decorator. A witness distinguishes selected-input data transfer (including local aliases, basic arithmetic, argument binding and an independently source-verified helper), condition dependence, both, or no selected-input dependency in the supported source model. Effects are literal SQL call-pattern candidates (argument dependence only, not a proof of the affected database field) and transaction markers. Every witness carries a saved file digest and zero-based UTF-8 byte coordinates, and parent IDs follow the source value chain. Branch-specific guards are separate from data_steps; no unconditional control claim is made beyond a join. Unknown dynamic calls, whole-object transfer across helpers, implicit value selection at a join, unsupported syntax and bounds are explicit gaps. Scoped workflows and dynamic/prefixed route decorators are not supported in this mode. Nothing is executed by the tool. A real application test remains necessary.

Impact witness mode describes historic graph reachability, not verified execution or a fresh data dependency. Changed or unverified anchors downgrade confidence. Regression planning treats reference-only calls as inferred and never authorizes skipping tests.

## Explicit line-to-decision associations

An ordinary local task may record a typed Markdown note reference in its handoff. A decision marker has the form [map:TASK:decision] followed by one JSON object with schema projectmap.line-decision.v1. Its fields are task, path (exact planned project-relative code path), lines (one-based inclusive range, at most 500 lines), source_sha256 (raw current source bytes), commit (the blamed source line commit), refs (typed line numbers in the same pinned note), and check_ids (declared check IDs). In refs, use goal, constraint, failed_hypothesis or rejected_option, rejection_reason, and decision (the substantive decision note, distinct from the marker). Every referenced line must be separately recorded in the same handoff note_refs, with its kind, path, line and note SHA-256. No free-form commit message becomes a decision or motive.

Run explain-line --root ROOT --path app.py --line 2. File-level matches remain candidates. A single explicit, current, source- and blame-bound association is reported separately from ambiguous or unknown attribution. Missing supporting links are listed; note bodies are not copied. Current selected checks require the same bound review and source snapshot, local runner receipt and a declared dependency on the code path. This is a recorded current result, not independent execution attestation or author approval. task_resume can display current declaration pointers but requires explain-line to check blame. Changed notes, changed source, invalid ranges, multiple associations and absent checks never establish missing reasoning. The tool does not run commands from notes.

## Observed handoff cutoff

For ordinary local tasks, save task_prepare before the edit, change_review before updating the index, run the predeclared check with run-check, consult rerun-plan, and explicitly checkpoint-task. New saved handoffs seal the existing plan/review, current source snapshot, graph and receipt hashes, check evidence index and append-only task-record prefix. The seal contains only observed event identity and statuses, not agent transcripts or commands from notes. It records counts of content-hash changes since the plan, not modification timestamps or a guessed first-edit time.

Use handoff-bundle --publish --strict to write a current immutable generation. Repeating the same successful publication is idempotent and keeps strict readiness. A later check, proposal, changed source, or changed task record makes the previous cutoff stale. Publication and recovery refuse that cutoff and retain the prior generation. A fresh explicit checkpoint is required to advance it. The live task_resume projection reports the old cutoff status separately from current task state. Legacy unsealed records are advisory; strict readiness requires a current seal. This is a local integrity boundary, not external execution attestation or independent acceptance. No commands are executed from saved notes.

## Explicit pytest phase evidence without a coverage dependency

The optional collector is never installed or invoked automatically. In an environment with pytest and MAP_PR_AI already installed, prepare a JSON source pin file containing {"source_files":{"mod.py":"<raw SHA-256>","test_mod.py":"<raw SHA-256>"}} for the exact allowed Python files. Explicitly run python -m pytest -p projectmap.pytest_capture --rootdir ROOT --projectmap-pins PINS.json --projectmap-capture RAW.json --projectmap-run-id RUN_ID (and the intended test selection). Write RAW.json outside the indexed project; it must not exist. The collector observes only the current process/thread during pytest setup/call/teardown; collection, subprocesses, worker processes, other threads and competing trace tools are not covered. A failed test can still produce a valid capture. An invalid, raced or oversized capture emits no usable observations.

Normalize explicitly with python -m projectmap.coverage_capture --root ROOT --artifact RAW.json --sha256 RAW_SHA --output NEW_DIRECTORY. It verifies source pins and phase statuses/times, preserves captured revision and raw artifact digest, and emits imported.json plus normalized-manifest.json. Import using python -m projectmap coverage-import --root ROOT --artifact imported.json --sha256 NORMALIZED_SHA --manifest normalized-manifest.json. Local hashes bind the supplied capture; no external signature or business-rule attestation is claimed. Teardown errors cannot become PASS. Changed files make prior outcomes historical. regression_plan with runtime_evidence=true keeps all required checks and suggests prior attributed tests; when the historical visible Git blob matches its recorded source hash, changed old lines give extra ranking priority. No historic blob read is performed in a restricted projection, and a missing/mismatched blob leaves only file-level evidence. Never skip other required tests based on this ranking.
