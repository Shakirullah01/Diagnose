# Diagnose — C4, уровень 3 (компоненты)

Диаграмма компонентов веб-приложения Django.

## Открыть

```text
docs/architecture/c4-architecture.html
```

## Structurizr DSL

```text
docs/architecture/workspace.dsl
```

## Компоненты

| Компонент | Модули |
|-----------|--------|
| Авторизация | `accounts/` |
| Профили детей | `children/` |
| Опросы | `surveys/views.py`, `urls.py` |
| Скоринг | `kid_scoring`, `rcdi_scoring`, `mchat_scoring`, `ejs_result` |
| Результаты | `result_display`, `parent_llm_summary`, `pdf_reports`, `reminders` |
| Очередь | `queue_policy`, `queue_dashboard`, `queue_state`, … |
| Уход и упражнения | `care.py`, `care_views.py` |
| Каталог опросов | `models.py`, `admin.py` |
