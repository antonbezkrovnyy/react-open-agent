# AGENTS.md — domain/

- Только pydantic, stdlib и публичные доменные primitives/models parser/normalization.
- Форма и identity — здесь; таксономическая валидация значений и mapping semantics —
  только в engine.
- Все сущности наследуют `RegistryModel` (`extra="forbid"`). Каждая модель имеет
  докстринг, каждое поле — содержательный `Field(description=...)`.
- `TaxonomySnapshot.content_hash` пересчитывается через `identified()` и включает
  consumed `MappingDefinition` collection; release version не входит. Порядок всех
  коллекций не влияет на hash; bundled seed сохраняет `mappings=[]` и 666 documents.
- RAW нельзя сделать source: normalized source — простое имя актуального normalized
  field. `TaxonomyObservation` хранит RAW только как untrusted `raw_evidence`, а его
  normalized values уже соединены с FieldDefinition metadata и обязательной lineage.
- Вердикты кейса закрыты: `reuse/extend/new_mapping/blocked`; `CaseForm` не содержит
  verdict или run identity. `CaseResult` собирается кодом, submitted status согласован
  с наличием результата. Других verdict/status-машин и неиспользуемых полей нет.
