> RC6 Public Preview: for the current source distribution, evidence boundary and limits, see [release notes](releases/1.0.0-rc6.en.md). Earlier release-specific observations below remain historical.

# Учебные примеры

[English](EXAMPLES.md) · [Установка](QUICKSTART.ru.md)

Все примеры в этом исходном репозитории — синтетические стенды. Перед индексацией или запуском скопируйте пример в отдельную папку.

| Каталог | Назначение |
|---|---|
| [onboarding](../examples/onboarding/) | Вход агента, поиск расчёта корзины с картой и решениями |
| [demo](../examples/demo/) | Небольшой код и UI для графа и Markdown-атласа |
| [polyglot](../examples/polyglot/) | Разные языки, адаптеры и профили релиза |
| [knowledge](../examples/knowledge/) | Документированные решения, манифесты и доказательства в коде |
| [versioned](../examples/versioned/) | Версионированные маршруты и учебные тесты |
| [continuity](../examples/continuity/) | Контекст задачи и передача работы |
| [comparison](../examples/comparison/) | Сравнение записанных наблюдений реализаций |
| [memory](../examples/memory/) | Синтетическое инженерное решение и перенос поведения |
| [client](../client/) | Опциональный клиент чтения; исходное руководство рассчитано на переносимую сборку |

Запускайте тесты самого MAP_PR_AI через `pytest -q tests`. Примеры — отдельные приложения/стенды, их тесты не следует автоматически собирать из корня: некоторым нужны собственные зависимости.
