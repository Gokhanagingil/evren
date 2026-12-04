"""Yürürlükteki kurum politikası (Z1.3/Z1.3b, ADR-0067): API tarafı.

Katman çekirdektedir (``evren_core.policy_layer.PolicyLayer``; görev çalışanı ve uzlaştırıcı da aynısını kullanır).
Politika okuyan her uç ``ctx.policy_md``'yi (istek başına bir kez) ya da ``current_metadata``'yı kullanır.
"""
from __future__ import annotations

from typing import Any

from evren_core.policy_layer import PolicyLayer

from .deps import Ctx


def layer(ctx: Ctx) -> PolicyLayer:
    lay = getattr(ctx.state, "policy_layer", None)
    if lay is None or lay.base is not ctx.state.metadata:
        lay = PolicyLayer(ctx.state.metadata)
        ctx.state.policy_layer = lay
    return lay


def current_metadata(ctx: Ctx) -> Any:
    """Dağıtılmış metadata + yürürlükteki politika setleri."""
    return layer(ctx).current(ctx.conn)


def ai_policy(ctx: Ctx) -> Any:
    """Yürürlükteki yapay zekâ yönetişimi + GRC Platformu'ndaki kayıtların yansıması (G1, ADR-0107). Kapıyı soran her
    uç (öneri, MCP, açıklama ve sorgu yardımcıları, Yapay zekâ sayfası) bunu kullanır; istek başına bir kez okunur."""
    from evren_core.ai_governance import with_grc
    cached = getattr(ctx, "_ai_policy", None)
    if cached is None:
        cached = with_grc(ctx.policy_md.ai_policy, ctx.conn)
        ctx._ai_policy = cached  # type: ignore[attr-defined]
    return cached
