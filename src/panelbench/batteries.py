"""The batteries a config's ``bess`` section describes.

The section is one battery's mapping, as every config has always written it, or a
list of them for a panel with several. Every reader takes it through here, so a
mapping and a list holding only that mapping describe the same panel, and none of
them reads one shape and misses the other. Validation has refused any other shape
(``validation.validate_section_shapes``) before a definition is built.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Mapping

    from panelbench.config_types import BESSConfigYAML


def battery_sections(config: Mapping[str, object]) -> tuple[BESSConfigYAML, ...]:
    """Each battery *config* describes, enabled or not, in config order: a mapping is
    one, a list is each of its entries, and an absent or null section is none."""
    return tuple(section for _, section in named_batteries(config))


def named_batteries(config: Mapping[str, object]) -> tuple[tuple[str, BESSConfigYAML], ...]:
    """``battery_sections``, each with the name a message gives it: ``bess`` for a
    mapping, ``bess[<index>]`` for an entry of a list."""
    bess = config.get("bess")
    # The section is the raw YAML mapping; its keys are those of BESSConfigYAML, which
    # the readers and validation check setting by setting.
    if isinstance(bess, dict):
        return (("bess", cast("BESSConfigYAML", bess)),)
    if isinstance(bess, list):
        return tuple(
            (f"bess[{index}]", cast("BESSConfigYAML", entry))
            for index, entry in enumerate(bess)
            if isinstance(entry, dict)
        )
    return ()


def enabled_batteries(config: Mapping[str, object]) -> tuple[BESSConfigYAML, ...]:
    """The batteries the panel publishes, in config order: those its config enables."""
    return tuple(section for section in battery_sections(config) if section.get("enabled"))


def first_enabled_battery(config: Mapping[str, object]) -> BESSConfigYAML | None:
    """The first battery the panel publishes, which the MID belongs to, or None."""
    return next(iter(enabled_batteries(config)), None)


def is_battery_list(config: Mapping[str, object]) -> bool:
    """Whether *config* lists its batteries, which only its YAML edits: the dashboard
    edits the one battery a mapping describes."""
    return isinstance(config.get("bess"), list)
