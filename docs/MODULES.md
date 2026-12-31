> RC6 Public Preview: for the current source distribution, evidence boundary and limits, see [release notes](releases/1.0.0-rc6.en.md). Earlier release-specific observations below remain historical.

# Source file reference / Справочник файлов

[EN/RU docs](README.md)

This reference covers every Python module in the packaged 0.19.0 source and the 43 test files. The original docstrings and comments are preserved byte-for-byte; descriptions below provide EN/RU navigation rather than changing behavior. / Справочник описывает каждый модуль и тестовый файл; исходные комментарии сохранены, здесь дана двуязычная навигация.

## Entrypoints / Точки входа

| File | English | Русский |
|---|---|---|
| [map.py](../map.py) | Portable CLI wrapper | CLI переносимого комплекта |
| [pyproject.toml](../pyproject.toml) | Package metadata, dependencies, MIT | Метаданные, зависимости, MIT |
| [client/map_client.py](../client/map_client.py) | Source-reader integration | Интеграция чтения исходника |
| [client/reading.py](../client/reading.py) | Excerpts and retained-context policy | Фрагменты и сохранённый контекст |
| [client/call_context.py](../client/call_context.py) | Call position and editor integration example | Пример позиции вызова и интеграции с редактором |

## Package / Пакет projectmap

| File | English | Русский |
|---|---|---|
| [`__init__.py`](../projectmap/__init__.py) | Package identity and metadata | Идентификатор и метаданные пакета |
| [`__main__.py`](../projectmap/__main__.py) | Python module entry point | Точка входа python -m projectmap |
| [`adapter_aiohttp.py`](../projectmap/adapter_aiohttp.py) | Static aiohttp route registrations | Статические регистрации маршрутов aiohttp |
| [`adapter_bindings.py`](../projectmap/adapter_bindings.py) | Literal HTTP and build bindings | Связи HTTP и сборки по литералам |
| [`adapter_chat.py`](../projectmap/adapter_chat.py) | Graph links from opt-in chat documents | Связи графа с документами чатов |
| [`adapter_docker.py`](../projectmap/adapter_docker.py) | Compose service declarations | Сервисы Docker Compose |
| [`adapter_env.py`](../projectmap/adapter_env.py) | Environment variables and examples | Переменные окружения и примеры конфигурации |
| [`adapter_fastapi.py`](../projectmap/adapter_fastapi.py) | FastAPI / Starlette routes and dependencies | Маршруты FastAPI / Starlette и зависимости |
| [`adapter_markdown.py`](../projectmap/adapter_markdown.py) | Document-to-source references | Ссылки документации на исходники |
| [`adapter_scripts.py`](../projectmap/adapter_scripts.py) | Static script launch relationships | Статические связи запуска скриптов |
| [`adapter_sqlalchemy.py`](../projectmap/adapter_sqlalchemy.py) | SQLAlchemy tables, columns and accesses | Таблицы, поля и обращения SQLAlchemy |
| [`adapter_web.py`](../projectmap/adapter_web.py) | Browser/API/template associations | Связи браузера, API и шаблонов |
| [`adapters.py`](../projectmap/adapters.py) | Framework adapter registry | Реестр адаптеров фреймворков |
| [`architecture.py`](../projectmap/architecture.py) | Explainable subsystem grouping | Объяснимая группировка подсистем |
| [`atlas.py`](../projectmap/atlas.py) | Markdown atlas generation | Формирование Markdown-атласа |
| [`behavior.py`](../projectmap/behavior.py) | Static behavior evidence from graph | Статические свидетельства поведения по графу |
| [`brief.py`](../projectmap/brief.py) | Budget-limited read-only projections | Ограниченные по бюджету представления чтения |
| [`bsl_bridge.py`](../projectmap/bsl_bridge.py) | Opt-in Atlas and Serena bridge | Подключаемый мост Atlas и Serena |
| [`budget.py`](../projectmap/budget.py) | Local token counter and fallback | Локальный подсчёт токенов и резервный режим |
| [`build.py`](../projectmap/build.py) | Graph construction pipeline | Конвейер построения графа |
| [`candidates.py`](../projectmap/candidates.py) | Callable/source candidate retrieval | Поиск кандидатов по функциям и исходникам |
| [`change_context.py`](../projectmap/change_context.py) | Context from actual changed inputs | Контекст по фактически изменённым файлам |
| [`cli.py`](../projectmap/cli.py) | Core command-line application | Основной CLI |
| [`compact_source.py`](../projectmap/compact_source.py) | Compact MCP excerpt presentation | Компактная выдача фрагментов MCP |
| [`comparison.py`](../projectmap/comparison.py) | Compare recorded observation sets | Сравнение наборов записанных наблюдений |
| [`config.py`](../projectmap/config.py) | Project settings and exclusions | Конфигурация проекта и исключения |
| [`consensus.py`](../projectmap/consensus.py) | Constrained candidate reranking | Ограниченное переупорядочение кандидатов |
| [`context.py`](../projectmap/context.py) | Index and file context for probes | Контекст индекса и файлов для проб |
| [`continuity.py`](../projectmap/continuity.py) | Local cross-client handoff | Локальная передача работы между клиентами |
| [`coverage.py`](../projectmap/coverage.py) | Coverage measurement across graph layers | Оценка охвата слоёв графа |
| [`descriptions.py`](../projectmap/descriptions.py) | Optional source-based local summaries | Опциональные локальные описания исходников |
| [`detect.py`](../projectmap/detect.py) | Project stack discovery | Определение стека проекта |
| [`evidence.py`](../projectmap/evidence.py) | Verify source locations without execution | Проверка позиций исходника без выполнения |
| [`export.py`](../projectmap/export.py) | HTML, JSON, GraphML and DOT export | Экспорт HTML, JSON, GraphML и DOT |
| [`extract.py`](../projectmap/extract.py) | Dispatch per-file extraction | Выбор парсера отдельного файла |
| [`following.py`](../projectmap/following.py) | Observe change without replacing verified graph | Наблюдение изменений без замены проверенного графа |
| [`freshness.py`](../projectmap/freshness.py) | Verify graph, Markdown and HTML against content | Проверка актуальности графа, Markdown и HTML |
| [`grammars.py`](../projectmap/grammars.py) | Tree-sitter grammar cache | Кэш грамматик Tree-sitter |
| [`graphbuf.py`](../projectmap/graphbuf.py) | Node IDs, edges and file-backed lookup | ID узлов, рёбра и поиск по файлам |
| [`history.py`](../projectmap/history.py) | Git history and changed-file relationships | История Git и связи затронутых файлов |
| [`hooks.py`](../projectmap/hooks.py) | Explicit Git hook setup and checks | Явная установка Git-хуков и проверки |
| [`hybrid.py`](../projectmap/hybrid.py) | Hybrid retrieval and optional local vectors | Гибридный поиск и локальные векторы |
| [`imports.py`](../projectmap/imports.py) | Resolve imports to files | Разрешение импортов к файлам |
| [`init.py`](../projectmap/init.py) | Initialize project configuration | Инициализация настроек проекта |
| [`insights.py`](../projectmap/insights.py) | Architecture and audit views | Архитектурные и проверочные представления |
| [`intent.py`](../projectmap/intent.py) | UI-linked search aliases | Поисковые альтернативы на основе UI |
| [`journal.py`](../projectmap/journal.py) | Local handoff journal; opt-in history | Локальный журнал передачи, импорт по разрешению |
| [`keywords.py`](../projectmap/keywords.py) | TF-IDF keywords from declarations | TF-IDF ключи из объявлений |
| [`knowledge.py`](../projectmap/knowledge.py) | Import structured project evidence | Импорт структурированных свидетельств проекта |
| [`knowledge_tools.py`](../projectmap/knowledge_tools.py) | Separate documented claims from graph observations | Отделение документированных утверждений от наблюдений |
| [`knowledge_view.py`](../projectmap/knowledge_view.py) | Compact entity views for atlas and HTML | Компактный список сущностей для атласа и HTML |
| [`lang_bsl.py`](../projectmap/lang_bsl.py) | Conservative BSL source extraction | Консервативный разбор исходников BSL |
| [`lang_html.py`](../projectmap/lang_html.py) | HTML/template parser | Разбор HTML и шаблонов |
| [`lang_python.py`](../projectmap/lang_python.py) | Python AST extraction | Разбор Python через AST |
| [`lang_regex.py`](../projectmap/lang_regex.py) | Regex fallback where needed | Резервный разбор регулярными выражениями |
| [`lang_specs.py`](../projectmap/lang_specs.py) | Tree-sitter language rule specifications | Правила языков для Tree-sitter |
| [`lang_treesitter.py`](../projectmap/lang_treesitter.py) | Shared Tree-sitter extraction logic | Общий разбор Tree-sitter |
| [`languages.py`](../projectmap/languages.py) | Language/extension/tier registry | Реестр языков и уровней анализа |
| [`layout.py`](../projectmap/layout.py) | Precomputed viewer layout | Предвычисленная раскладка карты |
| [`local_rerank.py`](../projectmap/local_rerank.py) | Optional isolated local reranker | Опциональный изолированный локальный реранкер |
| [`mcp_server.py`](../projectmap/mcp_server.py) | Read-oriented stdio MCP server | MCP-сервер stdio для навигации и чтения |
| [`memory.py`](../projectmap/memory.py) | Versioned engineering decisions | Версионированные инженерные решения |
| [`metrics.py`](../projectmap/metrics.py) | Graph connectivity, hubs and co-change metrics | Связность, хабы и метрики совместных правок |
| [`metrics_report.py`](../projectmap/metrics_report.py) | Markdown metric reporting | Отчёт по метрикам в Markdown |
| [`model.py`](../projectmap/model.py) | Symbol, call and import fact models | Модели фактов о символах, вызовах и импортах |
| [`neighbors.py`](../projectmap/neighbors.py) | One-hop descriptions | Описания соседних узлов |
| [`observations.py`](../projectmap/observations.py) | Named local behavioral evidence | Именованные локальные наблюдения поведения |
| [`orientation.py`](../projectmap/orientation.py) | Repository discovery without executing code | Ориентация в репозитории без исполнения кода |
| [`paths.py`](../projectmap/paths.py) | Common project path helpers | Общие операции с путями проекта |
| [`perspectives.py`](../projectmap/perspectives.py) | Complementary source/graph summaries | Дополняющие представления исходника и графа |
| [`portable.py`](../projectmap/portable.py) | Portable-specific integration and retrieval glue | Интеграция и поиск переносимой поставки |
| [`probes.py`](../projectmap/probes.py) | Independent coverage probes | Независимые пробы охвата |
| [`process_web.py`](../projectmap/process_web.py) | Static HTTP entry evidence | Статические свидетельства HTTP-входов |
| [`processes.py`](../projectmap/processes.py) | Static process descriptions | Статические маршруты процессов |
| [`python_calls.py`](../projectmap/python_calls.py) | Lexical Python call-site analysis | Лексический анализ Python-вызовов |
| [`reading.py`](../projectmap/reading.py) | Client-side verified excerpts | Клиент проверенных выборок исходника |
| [`regression.py`](../projectmap/regression.py) | Advisory regression plan based on pre-edit graph | Рекомендательный план регрессий по базовой карте |
| [`release.py`](../projectmap/release.py) | Opt-in release profiles and user journeys | Профили выпуска и пользовательские сценарии |
| [`rerank.py`](../projectmap/rerank.py) | Optional second-pass ranking | Опциональное повторное ранжирование |
| [`resolve.py`](../projectmap/resolve.py) | Resolve calls and base classes | Разрешение вызовов и базовых классов |
| [`scaffold.py`](../projectmap/scaffold.py) | Generate Markdown map skeleton | Генерация заготовки Markdown-карты |
| [`schema.py`](../projectmap/schema.py) | Graph schema and integrity rules | Схема графа и проверка целостности |
| [`source_window.py`](../projectmap/source_window.py) | Prioritized bounded source windows | Ограниченные приоритетные фрагменты исходника |
| [`task_tools.py`](../projectmap/task_tools.py) | Read-only task retrieval | Навигационные инструменты задач только для чтения |
| [`view.py`](../projectmap/view.py) | Graph data for local viewer | Данные графа для просмотрщика |
| [`workflow.py`](../projectmap/workflow.py) | Guidance, incidents and evidence-aware task lifecycle | Руководство, инциденты и цикл задач с доказательствами |
| [`worklog.py`](../projectmap/worklog.py) | Explicit local task records | Явные локальные записи задач |

## Local viewer / Просмотрщик

- [viewer.html](../projectmap/viewer/viewer.html) — map HTML / HTML-карта.
- [g6.min.js](../projectmap/viewer/vendor/g6.min.js) — bundled graph rendering library / библиотека отрисовки. [G6 license](../projectmap/viewer/vendor/G6-LICENSE.txt).

## Package tests / Тесты пакета

Run pytest -q tests. Each linked test file checks its named subsystem; test names and docstrings provide precise scenarios. / Запуск pytest -q tests. Названия и docstring тестов описывают точные сценарии.

| File | Test scope |
|---|---|
| [`test_adapter_chat.py`](../tests/test_adapter_chat.py) | adapter chat |
| [`test_adapters.py`](../tests/test_adapters.py) | adapters |
| [`test_architecture0130.py`](../tests/test_architecture0130.py) | architecture0130 |
| [`test_brief0160.py`](../tests/test_brief0160.py) | brief0160 |
| [`test_build_and_resolve.py`](../tests/test_build_and_resolve.py) | build and resolve |
| [`test_calls0190.py`](../tests/test_calls0190.py) | calls0190 |
| [`test_candidates.py`](../tests/test_candidates.py) | candidates |
| [`test_change_context0150.py`](../tests/test_change_context0150.py) | change context0150 |
| [`test_cli.py`](../tests/test_cli.py) | cli |
| [`test_compact0171.py`](../tests/test_compact0171.py) | compact0171 |
| [`test_consensus.py`](../tests/test_consensus.py) | consensus |
| [`test_continuity0120.py`](../tests/test_continuity0120.py) | continuity0120 |
| [`test_core_is_project_neutral.py`](../tests/test_core_is_project_neutral.py) | core is project neutral |
| [`test_depth_081.py`](../tests/test_depth_081.py) | depth 081 |
| [`test_descriptions.py`](../tests/test_descriptions.py) | descriptions |
| [`test_evidence082.py`](../tests/test_evidence082.py) | evidence082 |
| [`test_intent.py`](../tests/test_intent.py) | intent |
| [`test_knowledge0110.py`](../tests/test_knowledge0110.py) | knowledge0110 |
| [`test_lang_html.py`](../tests/test_lang_html.py) | lang html |
| [`test_lang_python.py`](../tests/test_lang_python.py) | lang python |
| [`test_lang_treesitter.py`](../tests/test_lang_treesitter.py) | lang treesitter |
| [`test_languages_and_grammars.py`](../tests/test_languages_and_grammars.py) | languages and grammars |
| [`test_layout_view_export.py`](../tests/test_layout_view_export.py) | layout view export |
| [`test_memory0100.py`](../tests/test_memory0100.py) | memory0100 |
| [`test_metrics.py`](../tests/test_metrics.py) | metrics |
| [`test_modern.py`](../tests/test_modern.py) | modern |
| [`test_neighbors.py`](../tests/test_neighbors.py) | neighbors |
| [`test_packaging.py`](../tests/test_packaging.py) | packaging |
| [`test_perspectives.py`](../tests/test_perspectives.py) | perspectives |
| [`test_portable.py`](../tests/test_portable.py) | portable |
| [`test_probes_and_check.py`](../tests/test_probes_and_check.py) | probes and check |
| [`test_process0140.py`](../tests/test_process0140.py) | process0140 |
| [`test_reading0180.py`](../tests/test_reading0180.py) | reading0180 |
| [`test_regression083.py`](../tests/test_regression083.py) | regression083 |
| [`test_release_070.py`](../tests/test_release_070.py) | release 070 |
| [`test_release_080.py`](../tests/test_release_080.py) | release 080 |
| [`test_rerank.py`](../tests/test_rerank.py) | rerank |
| [`test_routes091.py`](../tests/test_routes091.py) | routes091 |
| [`test_scaffold.py`](../tests/test_scaffold.py) | scaffold |
| [`test_schema_and_coverage.py`](../tests/test_schema_and_coverage.py) | schema and coverage |
| [`test_semantic_leader.py`](../tests/test_semantic_leader.py) | semantic leader |
| [`test_source0170.py`](../tests/test_source0170.py) | source0170 |
| [`test_workflow090.py`](../tests/test_workflow090.py) | workflow090 |
