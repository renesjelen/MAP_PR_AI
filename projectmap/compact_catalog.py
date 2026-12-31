"""Opt-in catalog projection; only metadata, never project content or tool execution."""
from __future__ import annotations

import json
import math
import re
from collections import Counter

DIRECT = ("agent_start", "project_overview", "task_prepare", "task_context")
SEARCH = "tool_catalog_search"
SCHEMA = "tool_schema"
INVOKE = "tool_invoke"
WRAPPERS = frozenset((SEARCH, SCHEMA, INVOKE))
PAGE_SIZE = 5

# General bilingual vocabulary for catalog capabilities, not project-specific keywords.
# Actual names and descriptions remain the source of truth.
ALIASES = {
    "search": "find lookup поиск найти",
    "symbol": "definition declaration signature определение сигнатура",
    "file": "file card metrics файл метрики",
    "callers": "incoming references call кто вызывает вызовы",
    "callees": "outgoing references call что вызывает вызовы",
    "neighbors": "graph connections окрестность связи",
    "impact": "dependencies affected changes влияние зависимости",
    "stats": "statistics map overview summary статистика сводка",
    "coverage": "coverage missing layers охват пропуски",
    "context_many": "batch context multiple names пакет контекст",
    "get_symbol_source": "read source code definition lines исходник исходный код строки",
    "explore": "navigate resolve source locations uncertain evidence навигация доказательства неоднозначность",
    "trace_flow": "flow trace call path трассировка цепочка вызовов",
    "detect_changes": "diff changed files изменения правки",
    "task_context": "task context retrieve evidence контекст задачи",
    "change_context": "change history context контекст изменений",
    "task_resume": "resume continue task continuity продолжить задача",
    "architecture_map": "architecture subsystem dependencies архитектура подсистемы",
    "process_map": "business process route workflow процесс маршрут",
    "behavior_map": "behavior runtime startup mode отказ запуск поведение",
    "project_knowledge": "knowledge declarations inventory знания декларации",
    "entity_atlas": "entity atlas permissions data сущность права данные",
    "function_history": "function git history commit история функции коммиты",
    "project_memory": "project memory incidents requirements память решения требования",
    "decision_history": "decision rationale history история решений основания",
    "migration_status": "migration progress перенос миграция",
    "agent_start": "startup orientation onboarding старт подключение ориентация",
    "project_overview": "orientation overview project purpose обзор проекта назначение",
    "project_environment": "environment languages manifests окружение языки",
    "project_commands": "commands build test run команды запуск",
    "project_health": "health freshness актуальность состояние",
    "applicable_rules": "rules constraints policy правила ограничения",
    "known_incidents": "known incidents regressions инциденты регрессии",
    "impact_analysis": "impact analysis components routes влияние анализ",
    "task_prepare": "plan prepare task checks подготовка план задачи",
    "change_review": "review changes scope проверка изменений",
    "task_complete": "completion evidence checks завершение доказательства",
    "record_lesson": "lesson proposal урок",
    "agent_handoff": "handoff transfer task передача задачи",
    "verify_task": "verify task model verification верификация проверка задачи",
    "regression_plan": "regression plan test changes план регрессии тесты",
    "release_context": "release routes build context релиз сборка",
    "release_impact": "release impact tests влияние релиз",
    "verify_map": "verify map integrity index проверка карты индекс",
    "context": "context file function контекст файл функция",
    "semantic_search": "semantic retrieval docs search семантический поиск документация",
    "architecture": "architecture stack entry dependencies архитектура стек",
    "quality": "quality stale missing graph качество свежесть",
    "bsl_report": "bsl atlas serena report отчёт 1с",
    "trace_report": "runtime trace observations отчёт вызовы наблюдения",
    "federation_map": "federation authorized repositories федерация репозитории",
    "port_compare_observations": "port compare observations migration compare сравнение перенос наблюдения",
    "sessions": "session listing журнал сессии",
    "session_read": "session history read читать журнал сессии",
}

INSTRUCTIONS = (
    "Compact catalog: start with agent_start, orient with project_overview, prepare with "
    "task_prepare or retrieve task_context. Search tools in Russian or English using "
    "tool_catalog_search (up to 5; repeat query with next_offset). Fetch the exact "
    "tool_schema before tool_invoke. Other native tools remain available via invoke. "
    "Use saved on-disk source; verify evidence and obey scope. "
    "For an unabridged native catalog launch without --compact-catalog."
)

def _schema(name, description, properties, required):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties,
                            "required": required, "additionalProperties": False}}

def schemas(native):
    text = {"type": "string", "minLength": 1, "maxLength": 256}
    name = {"type": "string", "minLength": 1, "maxLength": 128}
    return [s for s in native if s["name"] in DIRECT] + [
        _schema(SEARCH, "Find native tools by exact name or Russian/English keywords; up to 5 matches. Use next_offset with the same query for more.",
                {"query": text, "offset": {"type": "integer", "minimum": 0, "maximum": len(native)}}, ["query"]),
        _schema(SCHEMA, "Return the exact native tool schema by name (no execution).",
                {"name": name}, ["name"]),
        _schema(INVOKE, "Call a native tool by exact name with its schema arguments. Same validation and access rules as direct calls; wrappers cannot invoke wrappers.",
                {"name": name, "arguments": {"type": "object"}}, ["name", "arguments"]),
    ]

def tokens(value):
    return re.findall(r"[^\W_]+", value.casefold().replace("ё", "е"))

def search(native, query, offset=0):
    q = query.strip().casefold()
    exact = [s for s in native if s["name"].casefold() == q]
    if exact:
        ranked = exact
    else:
        query_tokens = set(tokens(q))
        docs = [Counter(tokens(s["name"] + " " + s["name"] + " " +
                               s.get("description", "") + " " + ALIASES.get(s["name"], "")))
                for s in native]
        avg = sum(sum(d.values()) for d in docs) / max(len(docs), 1) or 1
        counts = {t: sum(t in d for d in docs) for t in query_tokens}
        scores = []
        for s, d in zip(native, docs):
            size = sum(d.values())
            score = sum(math.log(1 + (len(docs) - counts[t] + 0.5) / (counts[t] + 0.5))
                        * d[t] * 2.2 / (d[t] + 1.2 * (0.25 + 0.75 * size / avg))
                        for t in sorted(query_tokens) if d[t])
            if score > 0:
                scores.append((-score, s["name"], s))
        ranked = [s for _, _, s in sorted(scores)]
    page = ranked[offset:offset + PAGE_SIZE]
    return {"matches": [{"name": s["name"], "description": s["description"][:240],
                         "direct": s["name"] in DIRECT} for s in page],
            "total": len(ranked),
            "next_offset": offset + PAGE_SIZE if offset + PAGE_SIZE < len(ranked) else None}

def valid_wrapper(name, args, catalog, validate):
    schema = next(s["inputSchema"] for s in schemas(catalog) if s["name"] == name)
    props = schema["properties"]
    return (isinstance(args, dict) and set(schema["required"]) <= args.keys() <= props.keys()
            and all(validate(v, props[k]) and
                    (props[k].get("type") != "object" or isinstance(v, dict)) and
                    (not isinstance(v, str) or len(v) <= props[k].get("maxLength", len(v)))
                    for k, v in args.items()))

def payload(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
