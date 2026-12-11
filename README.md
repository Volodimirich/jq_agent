# jq_agent

Локальный стенд для изменения структуры данных портфеля и запросов jq. Вход — согласованная Markdown-таблица D1–D8 и JSON-витрина инструментов D9. Конвертер объединяет их в один проверенный JSON. В репозитории есть схемы, код и вымышленные тестовые данные. Исходные клиентские файлы передаются отдельно.

## Запуск

Нужны Python 3.12+, uv и системный jq в PATH. Команды выполняются из корня репозитория.

```sh
uv sync --locked
uv run python -m unittest discover -s tests -v
# Поместите отдельно переданные portfolio.md и d9_equities.json в data/
uv run python -m jq_agent convert data/portfolio.md data/d9_equities.json data/snapshot.json
uv run python -m jq_agent catalog
uv run python -m jq_agent describe data/snapshot.json D2
uv run python -m jq_agent structure data/snapshot.json
```

При наличии обоих входных файлов общий запуск также сверяет значения метрик D1–D9 с исходными таблицами и карточками инструментов. Ожидаемые значения берутся непосредственно из локальных файлов. Для отдельного запуска этих проверок:

```sh
uv run python -m unittest discover -s tests -p test_data_metrics.py -v
```

В чистом клоне каталог `data/` содержит только пустую метку `.gitkeep`. При отсутствии обоих входов проверки на локальных данных пропускаются. Если передан только один файл, проверка завершается ошибкой.

Пример чтения количества инструментов. Результат содержит выбранные строки, ссылки на источник, число совпадений и смещение следующей страницы.

```sh
uv run python -m jq_agent query data/snapshot.json '{
  "dataset": "D2",
  "where": [
    {"path": "field", "op": "eq", "value": "quantity"},
    {"path": "entity.scope", "op": "eq", "value": "instrument"}
  ],
  "offset": 0,
  "limit": 10
}'
```

Условия объединяются через И. `eq` проверяет равенство с JSON-значением, `ge/le` — границы дат ISO. Для D9 путь задаётся от карточки инструмента, например `ticker`. Запрос с отсутствующим значением вернёт ноль совпадений. Неизвестный путь или показатель вызывает ошибку. Размер страницы — от 1 до 50. Для продолжения подставьте `next_offset` в следующий запрос.

## Где менять

| Файл | Назначение |
|---|---|
| [portfolio.schema.json](jq_agent/portfolio.schema.json) | Проверка нормализованного JSON, заголовки каталога, описания показателей |
| [portfolio_models.py](jq_agent/portfolio_models.py), [discovery.py](jq_agent/discovery.py) | Pydantic-модели и описание выбранного раздела с фактически доступными уровнями и периодами |
| [table_portfolio.py](jq_agent/table_portfolio.py) | Преобразование исходной Markdown-таблицы в наблюдения D1–D8 |
| [__main__.py](jq_agent/__main__.py) | Конвертация D1–D9, валидация и команды стенда |
| [reader.py](jq_agent/reader.py), [select.jq](jq_agent/select.jq) | Контракт и проверка запроса, чтение одной страницы |
| [snapshot.jq](jq_agent/snapshot.jq) | Обзор полей и типов по фактическим строкам |
| [test_handoff.py](tests/test_handoff.py) | Сквозная проверка от вымышленных исходников до ответа jq |

Все входные файлы, созданный snapshot и результаты запросов храните в `data/`. Каталог исключён из Git целиком. Конвертер рассчитан на текущую редакцию таблицы и её заголовки; при изменении входного формата обновите адаптер и тестовый пример.
