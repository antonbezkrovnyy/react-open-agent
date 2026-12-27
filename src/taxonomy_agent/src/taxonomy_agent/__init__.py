"""Normalized-event mapping to the MaxPatrol SIEM taxonomy.

Runtime classes are mode-scoped: `taxonomy_agent.services.factory.RuntimeNativeTaxonomy`
(Factory) and `taxonomy_agent.services.mp.runtime.RuntimeMpTaxonomy` (MP). The package
root intentionally exports neither, so importing `taxonomy_agent` never loads the MP SDK.
"""

__all__: list[str] = []
