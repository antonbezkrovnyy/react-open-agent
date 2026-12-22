# Immutable XML acceptance inputs

Original 4698/4702 formula.xp, metainfo.yaml and raw/norm pairs are copied byte for
byte from the MP SIEM corpus. `manifest.json` pins all 34 files and the native
probe answers. There are two source formulas, 15 events, 13 XML enrichments and
two old events whose TaskContent is not an XML string.

`native.json` records isolated source, input, compiler status and normalization
answers for 95 probes. 79 compile successfully; four earlier `csv` probes have
an incorrect arity and are compiler refusals, not indexing answers. The corrected
ordinary-index probes are in batch native-final. Parent/subformula formats are
independent, and XML binding follows the first format-path component. Unary
operator chains are preserved: --0 is a dynamic index, not a literal zero.

Run `PYTHONPATH=src:tests python tests/tools/export_xml_acceptance.py OUTPUT_DIR`
from the converter root to generate the four Rust fixtures. MP SIEM is needed only
to regenerate native answers. Keep raw research logs and graphs outside OpenSpec.
