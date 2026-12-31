"""Opt-in presentation for one stdio MCP child. Receipts stay out of model-visible text."""
from __future__ import annotations

from collections import OrderedDict
import json

from .brief import stamp, wire
from .budget import counter
from .source_window import OPTIONS

_TOO_SMALL = wire(dict(view="details_required", partial=True, reason="budget"))


def _present(row, count, budget):
    if row["view"] not in ("source", "unchanged"):
        return wire(row)
    start, stop = row["span"]
    title = f"{row['path']}:{start}-{stop}"
    if row.get("at"):
        title = " -> ".join([row["at"], *row["via"], title])
    if row.get("call_site"):
        r,a,b = row["call_site"]["utf16"]
        title += f" [use {r}:{a}-{b} UTF16]"
    if row.get("observed"):
        title += " [observed " + row["observed"]["receiver"] + "]"
    if row.get("scip"):
        title += " [SCIP " + row["scip"]["status"] + "]"
    if not row["partial"]:
        text = title + "\n" + "\n".join(line for _, line in row["lines"])
    else:
        bits = [title, row["view"], "partial"]
        for key in ("reset", "matches", "reused", "remaining", "next_offset", "receipt_partial"):
            if row.get(key) is not None:
                bits.append(f"{key}={int(row[key])}")
        text = "\n".join([" ".join(bits)] + [f"{i} {line}" for i, line in row["lines"]])
    if count(text) <= budget:
        return text
    # Keep whole rows and the exact call contract even under byte accounting.
    encoded = wire(row)
    if count(encoded) <= budget:
        return encoded
    return _TOO_SMALL


class CompactSource:
    """The owner must keep the indicated context. A different session starts empty."""
    def __init__(self, handler):
        self.handler = handler
        self.scope = None
        self.receipts = OrderedDict()

    def __call__(self, graph, args):
        if "since" in args:
            raise ValueError("Для ручного since запустите обычный MCP")
        if args.get("receiver") == "?":
            return self.handler(graph, args)
        if args.get("with_revision"):
            self.receipts.clear()
            self.scope = None
            return self.handler(graph, args)
        session = args.get("session")
        scope = stamp([str(graph.root.resolve()), args.get("profile"), session]) if session else None
        if not session or scope != self.scope:
            self.receipts.clear()
            self.scope = scope
        if "at" not in args and OPTIONS.keys().isdisjoint(args):
            return self.handler(graph, args)
        key = stamp([args["query"], args.get("at"), args.get("at_utf16"), args.get("receiver")])
        request = dict(args)
        if session and key in self.receipts:
            request["since"] = self.receipts.pop(key)
        # resolve, profile filtering, file digest and span checks always run, even on a hit.
        row = json.loads(self.handler(graph, request))
        receipt = row.pop("receipt", None)
        response = _present(row, counter(graph.root), args.get("max_tokens", 768))
        if session and receipt and row["view"] in ("source", "unchanged"):
            if response != _TOO_SMALL:
                self.receipts[key] = receipt
                if len(self.receipts) > 128:
                    self.receipts.popitem(last=False)
        return response


def enable(server):
    tools = []
    for name, description, props in server.TOOLS:
        if name == "get_symbol_source":
            description = ("Для импорта Python или SCIP at=файл.py:строка вызова, query как в коде без скобок. receiver=? — классы из журнала, полное имя — наблюдавшийся переход. focus — буквальное совпадение, radius — соседи. "
                           "max_tokens ограничивает выборку. Только если храните предыдущие ответы, "
                           "укажите уникальную session для исключения повторов. Без неё чтение заново. with_revision — JSON без session.")
            props = {k:v for k,v in props.items() if k != "since"}
        tools.append((name, description, props))
    server.TOOLS = tools
    server.HANDLERS["get_symbol_source"] = CompactSource(server.HANDLERS["get_symbol_source"])
