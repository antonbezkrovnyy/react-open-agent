# AGENTS.md — domain/

- Только pydantic, stdlib и публичные доменные primitives/models parser/normalization.
- Форма и identity — здесь; таксономическая валидация значений и mapping semantics —
  только в engine.
- Все сущности наследуют `RegistryModel` (`extra="forbid"`). Каждая модель имеет
  докстринг, каждое поле — содержательный `Field(description=...)`.
- `TaxonomySnapshot.content_hash` пересчитывается через `identified()`; release version
  в содержимое не входит. Порядок коллекций не влияет на hash.
- RAW нельзя сделать source: normalized source — простое имя актуального normalized
  field. `TaxonomyObservation` хранит RAW только как untrusted `raw_evidence`, а его
  normalized values уже соединены с FieldDefinition metadata и обязательной lineage.
- Никаких verdict/status-машин и неиспользуемых полей для будущего LLM/storage.
