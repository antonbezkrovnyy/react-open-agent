# Parser Registry

Документация двух самостоятельных агентов:

- **parser agent** (`src/parser_registry/`) — исследует RAW-логи, собирает
  кирпичики, публикует Registry и исполняет парсеры;
- **normalization agent** (`normalization/src/normalization/`) — нормализует извлечённые
  поля поверх результата парсера.

Порядок чтения: сначала parser, затем normalization.

## С чего начать

- [Карта документации](map.md) — что где лежит.
- [Глоссарий](glossary.md) — единые определения терминов.
- [API reference](reference/parser-domain-engine.md) — структуры данных и
  сигнатуры, сгенерированные прямо из кода.

## Термины на этой странице

*[RAW]: исходная текстовая запись лога, которую разбирает parser.
*[Registry]: опубликованный набор Literal, Atom, Composite и ParserDefinition.
*[Normalization]: отдельная подсистема поверх captures парсера.
