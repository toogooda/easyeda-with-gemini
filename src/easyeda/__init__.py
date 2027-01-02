"""EasyEDA Pro Schematic Reviewer package."""

from .server import (
    audit_schematic,
    get_datasheet,
    get_design_notes,
    get_part_profile,
    list_cached_parts,
    reevaluate_live_report,
    save_part_profile,
    set_design_notes,
)

cache_part_profile = save_part_profile

__all__ = [
    "audit_schematic",
    "cache_part_profile",
    "get_datasheet",
    "get_design_notes",
    "get_part_profile",
    "list_cached_parts",
    "reevaluate_live_report",
    "save_part_profile",
    "set_design_notes",
]
