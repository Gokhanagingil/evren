"""Kurallar görünümü (salt okunur): tek kaynak ``evren_core.rule_center.rules_view`` (demo üreticisiyle ortak)."""
from __future__ import annotations

from typing import Any

from evren_core.metadata import Metadata
from evren_core.rule_center import rules_view

__all__ = ["build_rules_view"]


def build_rules_view(md: Metadata) -> dict[str, Any]:
    return rules_view(md)
