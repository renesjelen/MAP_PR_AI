"""Build a bounded initial context from an editor's explicit Python call location.

Only use already authorized paths. The caller owns transport, model selection
and delivery. This module does not send anything to a model.
"""
from __future__ import annotations

import argparse
import json
if __package__:
    from .map_client import connection
else:
    from map_client import connection


def for_editor(reader, path, line, callee, *, max_tokens=768):
    if (type(line) is not int or line <= 0 or not isinstance(path, str) or
            not path.endswith(".py") or any(c in path for c in ":\r\n") or
            not isinstance(callee, str) or not all(n.isidentifier() for n in callee.split("."))):
        raise ValueError("Expected relative Python path, line and dotted name")
    path = path.replace("\\", "/")
    if any(n in ("", ".", "..") for n in path.split("/")):
        raise ValueError("Use a normalized path relative to the project")
    at = f"{path}:{line}"
    result = reader.source(callee, at=at, max_tokens=max_tokens, force=True)
    data = {"at": at, "query": callee}
    if result.view == "error":
        # An operational failure cannot establish absence of a definition.
        reason = result.text.removeprefix("Ошибка: ")
        status = "unresolved" if reason.startswith("Нет однозначного перехода по явному импорту Python.") else "blocked"
        return dict(data, status=status, detail=result.text)
    if result.view != "source" or not result.lines:
        return dict(data, status="blocked", detail=result.text)
    return dict(data, status="located", path=result.path, context=result.text,
                next_offset=result.next_offset)


def main():
    parser = argparse.ArgumentParser(description="Read one Python call from a MAP_PR_AI project")
    for key in ("tool", "root", "path", "callee"):
        parser.add_argument("--"+key, required=True)
    parser.add_argument("--line", type=int, required=True)
    parser.add_argument("--profile")
    args = parser.parse_args()
    with connection(args.tool, args.root, profile=args.profile) as reader:
        result = for_editor(reader, args.path, args.line, args.callee)
    print(json.dumps(result, ensure_ascii=False))
    return {"located": 0, "unresolved": 1, "blocked": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
