# MP SIEM 28.0 taxonomy snapshot provenance

Artifact: `mp_siem_28.0.json`
Taxonomy: `mp_siem_28.0`
Locale: `ru-RU`
Extracted: `2026-12-18T14:02:13.508060+00:00`
Documentation downloaded: `2026-12-18T12:18:38.553400+00:00`

The snapshot was extracted from the official raw API JSON documents and their HTML
`content`, not from the Markdown copies. HTML rowspans/colspans and multi-value
category cells were expanded. Full source URLs, raw JSON hashes, HTML content hashes,
and manifest verification results are in `mp_siem_28.0.provenance.json`.

## Counts and identity

- Fields: **301** (9 required, 41 automatic), including `datafield1..20` and `numfield1..5`.
- Enum values: **311**, associated with 14 fields.
- Category rows: **311** logical rows from 242 physical table rows; 17 generic values
  and 64 generic/high pairs.
- Search documents derivable as fields + values + categories: **923**.
- Mappings: **0**.
- Canonical `TaxonomySnapshot.content_hash`:
  `46690162f81b263d3a8e3b09b63e2aa202af0a52498616eff3e9173ec4e05972`.
- Snapshot file SHA-256:
  `e91e615a82dea590de6a86ec1ed628b5e69dcf8b2dee0a4f9e38fd3ca6b7808d`.

## Official sources

- [2203906443 — event field schema](https://help.ptsecurity.com/ru-RU/projects/siem/28.0/help/2203906443)
- [1084849419 — action/object/status/subject Enum values](https://help.ptsecurity.com/ru-RU/projects/siem/28.0/help/1084849419)
- [1084831115 — event_src.category values](https://help.ptsecurity.com/ru-RU/projects/siem/28.0/help/1084831115)
- [1084763531 — category.generic/high/low hierarchy](https://help.ptsecurity.com/ru-RU/projects/siem/28.0/help/1084763531)
- [1083806731 — data types](https://help.ptsecurity.com/ru-RU/projects/siem/28.0/help/1083806731)
- [1635850379 — incident aggregation Enum values](https://help.ptsecurity.com/ru-RU/projects/siem/28.0/help/1635850379)
- [1635742475 — incident severity_behavior values](https://help.ptsecurity.com/ru-RU/projects/siem/28.0/help/1635742475)
- [2079369739 — incident.category values and incident type/category associations](https://help.ptsecurity.com/ru-RU/projects/siem/28.0/help/2079369739)

## Validation

Passed in the existing `src/taxonomy_agent` environment with
`TaxonomySnapshot.model_validate`, `identified()`, and a second
`TaxonomySnapshot.model_validate_json` after writing the canonical hash. Collection
uniqueness, data-type coverage, and content-hash recalculation also passed.

## Structural limitations and explicit non-guesses

1. `time` is documented as required for normalization and automatic for correlation.
   The normalization-oriented snapshot therefore stores `required=true,
   automatic=false`. `correlation_type` is required only for correlation, so its
   normalization-oriented `required` flag is false. Exact source labels are retained
   in the JSON provenance.
2. The schema contains two `subevents.missed` rows. One says `UUIDLis`; the other
   separately says `UUIDList`. The latter is retained because field names must be
   unique and `UUIDList` is an official data type. Both source rows are retained in
   provenance; no silent spelling correction was made.
3. No allowed-value lists were found for `object.account.provider` or
   `subject.account.provider`. No values were invented for those Enum fields.
4. The category hierarchy table has no description column, so every
   `TaxonomyCategory.description` is an empty string rather than a fabricated text.
5. All 34 `incident.category` values were derived from the official incident `type`
   column. Their type-to-category associations cannot be represented by
   `TaxonomySnapshot`, so they are preserved explicitly in the JSON provenance.
   There are **no unresolved category/Enum associations**.
6. `category.generic`, `category.high`, and `category.low` are documented as `String`,
   not `Enum`; their valid combinations are represented by `categories`, not by
   fabricated Enum entries.
7. Documented Unicode lookalikes were preserved exactly: `generator.type` value
   `logсollector` contains Cyrillic `с` (U+0441), and
   `incident.aggregation.closed_behavior` value `аppend` starts with Cyrillic `а`
   (U+0430).

## RuBackup constants

All constants used by the planned RuBackup 603 MP artifact are valid in this snapshot:
`subject=account`, `action=remove`, `object=resource`, `status=success`,
`importance=info`, and `event_src.category=Backup server`.

All RuBackup targets used by the plan exist and are non-automatic, including `time`,
`subject.account.name`, `object.type`, `src.ip`, `event_src.vendor`,
`event_src.title`, `event_src.category`, and `id`.
