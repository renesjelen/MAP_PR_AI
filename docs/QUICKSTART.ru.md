# Быстрый старт — 1.0.0-rc6

Исходная поставка, Python 3.10+. Начните с отдельной копии проекта, без запросов к моделям. Для получения грамматик может потребоваться интернет.

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[tokens,scip]"
$root = Join-Path $env:TEMP ("map-pr-ai-demo-" + [guid]::NewGuid().ToString("N"))
Copy-Item -Recurse examples\onboarding $root
.\.venv\Scripts\python.exe map.py version
.\.venv\Scripts\python.exe map.py setup --root $root --no-models
.\.venv\Scripts\python.exe map.py call --root $root --no-models agent_start --max-tokens 768
```

Для Linux/macOS используйте bin/python виртуальной среды и соответствующие команды оболочки. Полная квалификация на чистых платформах ещё открыта.

## Конфигурация MCP

Соберите локальный wheel точной версии и сформируйте конфигурацию:

```powershell
.\.venv\Scripts\python.exe -m pip wheel --no-deps . -w dist
$wheel = (Resolve-Path .\dist\projectmap-1.0.0rc6-py3-none-any.whl).Path
.\.venv\Scripts\python.exe map.py mcp-config --root $root --no-models --uvx-from $wheel
```

Конфигурация использует uvx и конкретный локальный wheel. Установите uv отдельно; wheel сохраняйте неизменным. Можно указать абсолютный путь к map-pr-ai из виртуального окружения и аргументы ["mcp","--root","<абсолютный путь проекта>","--no-models"]. Проверьте конфигурацию перед добавлением. Изменение настроек редактора, импорт истории и локальные модели включаются явно. Обёртка client/ предназначена для отдельного переносимого runtime и здесь поставляется только исходниками.

## Ведение живой карты

1. Начните с agent_start; восстановите задачу по ID.
2. До правки сохраните task_prepare с областью работы, ID проверок и разрешёнными командами.
3. До обновления индекса сохраните change_review; проверяйте сведения по исходникам.
4. Запускайте доверенные команды явно через run-check, сверяйте rerun-plan и фактические результаты.
5. Сохраните checkpoint-task; проверьте handoff-bundle с --strict. Контрольная точка не означает прохождение теста или независимую приёмку.

[Ограничения RC6](releases/1.0.0-rc6.ru.md).
