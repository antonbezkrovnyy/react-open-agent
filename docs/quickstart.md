# Quickstart

## Зачем эта страница

Понять за минуту, что такое Parser Registry, из каких понятий он состоит и
что читать дальше. Детали здесь не раскрываются: на каждое понятие есть
ссылка на страницу с подробностями.

## Что это

Parser Registry — система, которая автоматически исследует, разрабатывает,
проверяет, публикует и исполняет парсеры для структурирования сырых
текстовых записей (RAW-логов). Результат работы парсера — набор captures
(извлечённых полей), из которых дальше строятся модели данных, метрики и
дашборды.

Поверх parser agent работает отдельный normalization agent: он берёт
captures парсера и приводит их к семантически осмысленным полям.

```mermaid
flowchart LR
  RAW[RAW] --> D[Dispatch]
  D -->|covered| P[ParserDefinition]
  D -->|unknown| A[Agent research]
  D -->|ambiguous| R[Reject / diagnosis]
  P --> L[Layer DAG]
  L --> C[Captures]
  A --> DR[Draft]
  DR --> V[Validation]
  V --> PUB[Publication]
  PUB --> REG[Registry Release]
  REG --> D
  C --> N[Normalization]
```

## Ключевые понятия

| Понятие | В одну строку | Подробно |
|---|---|---|
| RAW | Исходная текстовая запись лога. | [Домен](reference/parser-domain-engine.md) |
| Literal | Именованный набор точных строк. | [Глоссарий](glossary.md) |
| Atom | Именованный regex-паттерн, минимальный кирпичик. | [Глоссарий](glossary.md) |
| Composite | Именованная грамматика из ссылок `%{NAME}`. | [Глоссарий](glossary.md) |
| Layer | Один шаг обработки: pattern или codec. | [Глоссарий](glossary.md) |
| ParserDefinition | Законченный парсер из слоёв, полей и Evidence. | [Глоссарий](glossary.md) |
| Dispatch | Выбор парсера: covered / ambiguous / unknown. | [Глоссарий](glossary.md) |
| RegistrySnapshot | Полный снимок Registry на версии. | [Глоссарий](glossary.md) |
| Release | Опубликованный неизменяемый снимок. | [Глоссарий](glossary.md) |
| Normalization | Отдельная подсистема поверх captures. | [Глоссарий](glossary.md) |

## Карта документации

- [Карта документации](map.md) — все разделы и что читать под какой вопрос.
- [Глоссарий](glossary.md) — определения терминов.
- [API reference](reference/parser-domain-engine.md) — структуры данных и
  сигнатуры, сгенерированные из кода.

## Куда дальше

Начни с [карты документации](map.md): там есть таблица «вопрос → страница».
Если интересует конкретная структура данных — открой
[API reference](reference/parser-domain-engine.md).

## Термины на этой странице

*[RAW]: исходная текстовая запись лога.
*[Dispatch]: выбор парсера для конкретной RAW.
*[Layer DAG]: граф слоёв парсера с явными источниками.
*[Captures]: извлечённые парсером поля.
*[Registry]: опубликованный набор кирпичиков и парсеров.
