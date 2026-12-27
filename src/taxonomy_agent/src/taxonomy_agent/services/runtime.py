"""Neutral taxonomy runtime facade: Factory runtime, mode selection, compat exports.

`RuntimeMpTaxonomy` lives in `services.mp.runtime`; this module must not import
it at module level so a Factory process never loads the MP SDK through the
facade. Use `runtime_class_for_mode` for mode-bound construction.
"""

from taxonomy_agent.services.factory import RuntimeNativeTaxonomy


def runtime_class_for_mode(target_mode: str | None = None) -> type:
    """One process runs one mode; resolve the runtime class from TAXONOMY_TARGET_MODE.

    The MP import is lazy on purpose.
    """
    from taxonomy_agent.config import Settings

    selected = target_mode or Settings.from_env().selected_target_mode
    if selected == "mp":
        from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy
        return RuntimeMpTaxonomy
    return RuntimeNativeTaxonomy


__all__ = ["RuntimeNativeTaxonomy", "runtime_class_for_mode"]
