"""İşletim sistemleri ve üretici adları (C1.4, F1-35, ADR-0085): normalleştirme kataloğunun CMDB'deki karşılığı.

ServiceNow işletim sistemini serbest metin tutar; Evren bunu kataloğa (``ctx.policy_md.normalization_policy``; panelden
değişir, ADR-0067) okuma anında eşler: hangi işletim sisteminde kaç makine çalışıyor, sürüm türü, destek bitişi (yaşam
sonu kataloğundaki ürünle bağ), kataloğa eşlenmeyen yazımlar, adı ile sürümü çelişen kayıtlar. Üretici adı uzlaştırıcıda
şirket kaydına çözülür; çözülemeyen adlar burada sayılır. Sayılar kişinin okuyabildiği CI'lardan (koşullu okuma). Yazmaz.
"""
from __future__ import annotations

from datetime import UTC, datetime
from difflib import get_close_matches
from typing import Any

from fastapi import APIRouter, Depends

from evren_core.governance import NOT_RETIRED_SQL
from evren_core.lifecycle import STATE_TR
from evren_core.metadata import metadata_field_resolver
from evren_core.normalization import OS_CLASS, company_key, os_classify_sql, summarize_os

from ..deps import Ctx, context

router = APIRouter(prefix="/api/v1", tags=["normalleştirme"])

MAX_VALUES = 30
#: CI listesinde ayrıntıya iniş (``isletim-sistemi.<kimlik>`` ayrıca): eşlenmeyen, çelişen, girilmemiş; çözülemeyen üretici
SCOPES = {"isletim-sistemi-eslenmemis": "İşletim sistemi kataloğa eşlenmedi",
          "isletim-sistemi-celiskili": "İşletim sisteminin adı ile sürümü çelişiyor",
          "isletim-sistemi-bos": "İşletim sistemi girilmemiş",
          "uretici-cozulemedi": "Üretici adı şirket kaydına çözülemedi"}


def _today() -> Any:
    return datetime.now(UTC).date()


def _computers(md: Any) -> list[str]:
    return sorted(md.hierarchy.descendants(OS_CLASS) | {OS_CLASS})


def _fields(md: Any, alias: str) -> tuple[str, str]:
    resolve = metadata_field_resolver(md, OS_CLASS, alias)
    return resolve("os").sql, resolve("os_version").sql


def scope_sql(ctx: Ctx, scope: str, alias: str = "ci") -> tuple[str, list[Any]] | None:
    """CI listesi kapsamı; tanımsızsa ``None``."""
    md = ctx.policy_md
    pol = md.normalization_policy
    if scope == "uretici-cozulemedi":
        return ("EXISTS (SELECT 1 FROM cmdb.ci_reconciliation_state s WHERE s.ci_sys_id = "  # noqa: S608  # nosec B608
                f"{alias}.sys_id AND s.conflicts -> '_dropped' ? 'manufacturer')"), []
    os_sql, v_sql = _fields(md, alias)
    filled = f"(btrim(coalesce({os_sql}, '')) <> '' OR btrim(coalesce({v_sql}, '')) <> '')"
    # Sekmedeki sayılarla aynı küme: emekli CI'lar sayılmaz
    in_class = f"({alias}.sys_class_name = ANY(%s) AND {NOT_RETIRED_SQL.replace('c.', alias + '.')})"
    if scope == "isletim-sistemi-bos":
        return f"({in_class} AND NOT {filled})", [_computers(md)]
    if scope.startswith("isletim-sistemi.") and pol.entry(scope[16:]):
        case, params = os_classify_sql(md, pol, alias)
        return f"({in_class} AND {case} = %s)", [_computers(md), *params, scope[16:]]
    if scope == "isletim-sistemi-eslenmemis":
        case, params = os_classify_sql(md, pol, alias)
        return f"({in_class} AND {filled} AND {case} IS NULL)", [_computers(md), *params]
    if scope == "isletim-sistemi-celiskili":
        by_name, p1 = os_classify_sql(md, pol, alias, tiers=(1,))
        by_version, p2 = os_classify_sql(md, pol, alias, tiers=(2,))
        return (f"({in_class} AND {by_name} IS NOT NULL AND {by_version} IS NOT NULL AND {by_name} <> {by_version})",
                [_computers(md), *p1, *p2, *p1, *p2])
    return None


def scope_label(ctx: Ctx, scope: str) -> str | None:
    if scope in SCOPES:
        return SCOPES[scope]
    e = ctx.policy_md.normalization_policy.entry(scope[16:]) if scope.startswith("isletim-sistemi.") else None
    return f"İşletim sistemi: {e.label}" if e else None


def _support(md: Any, entry: Any, today: Any) -> dict[str, Any]:
    life = md.lifecycle_policy
    product = next((p for p in life.products if entry is not None and p.id == entry.lifecycle), None)
    if product is None:
        return {"state": "unknown", "state_tr": "Destek bitişi bilinmiyor", "end": None, "product": None}
    st = product.state(today, life.warn_months)
    return {"state": st, "state_tr": STATE_TR[st], "end": product.end.isoformat(), "product": product.id}


def ci_os(ctx: Ctx, doc: dict[str, Any]) -> dict[str, Any] | None:
    """CI ayrıntısındaki işletim sistemi satırı: katalog satırı, sürüm türü, destek, çelişki. Bilgisayar değilse ``None``."""
    md = ctx.policy_md
    if not md.hierarchy.is_a(doc["sys_class_name"], OS_CLASS):
        return None
    attrs = doc.get("class_attributes") or {}
    raw, ver = attrs.get("os"), attrs.get("os_version")
    pol = md.normalization_policy
    entry = pol.classify_os(raw, ver)
    if not str(raw or "").strip() and not str(ver or "").strip():
        return {"state": "empty", "raw": None, "version": None}
    if entry is None:
        return {"state": "unmatched", "raw": raw, "version": ver}
    conflict = pol.version_conflict(raw, ver)
    return {"state": "matched", "raw": raw, "version": ver, "entry": entry.to_json(),
            "edition": pol.edition_of(entry, raw), "support": _support(md, entry, _today()),
            "conflict": conflict.to_json() if conflict else None}


@router.get("/operating-systems")
def operating_systems(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """İşletim sistemi kataloğu: aile → sürüm, makine sayısı, sürüm türü, destek; eşlenmeyen yazımlar; üretici adları."""
    md = ctx.policy_md
    pol = md.normalization_policy
    today = _today()
    f = ctx.read_filter("cmdb_ci", "c")
    flt, fparams = (f"AND ({f[0]})", list(f[1])) if f else ("", [])
    os_sql, v_sql = _fields(md, "c")
    rows = ctx.conn.execute(
        f"SELECT {os_sql}, {v_sql}, count(*) FROM cmdb.cmdb_ci c "  # noqa: S608  # nosec B608 - alanlar sözlükten
        f"WHERE c.sys_class_name = ANY(%s) AND {NOT_RETIRED_SQL} {flt} GROUP BY 1, 2",
        [_computers(md), *fparams]).fetchall()
    out = summarize_os(rows, pol, lambda e: _support(md, e, today), max_values=MAX_VALUES)
    return {
        **out, "today": today.isoformat(),
        "support_tr": {k: (STATE_TR[k] if k != "unknown" else "Destek bitişi bilinmiyor") for k in out["support"]},
        "manufacturers": _manufacturers(ctx, flt, fparams),
        "can": {"policy": ctx.grant("policy", "policy_draft").allowed},
        "note": "İşletim sistemi kaynağın yazdığı gibi saklanır (ServiceNow ile aynı alan); katalog okuma anında eşler, "
                "değişince hemen yansır. Destek bitişi yaşam sonu kataloğundan okunur.",
    }


def _suggest(key: str, keys: dict[str, str]) -> str | None:
    """Çözülemeyen ada en yakın şirket kaydı: önce önek ("hewlettpackard" → "hewlettpackardenterprise"), yoksa yazım
    benzerliği. Yalnız öneridir; takma adı Politika yöneticisi ekler."""
    if not key:
        return None
    prefix = sorted((k for k in keys if min(len(k), len(key)) >= 3 and (k.startswith(key) or key.startswith(k))),
                    key=lambda k: abs(len(k) - len(key)))
    if prefix:
        return keys[prefix[0]]
    close = get_close_matches(key, list(keys), n=1, cutoff=0.75)
    return keys[close[0]] if close else None


def _manufacturers(ctx: Ctx, flt: str, fparams: list[Any]) -> dict[str, Any]:
    """Üretici adları: çözülen şirket kayıtları ve çözülemeyen adlar (en benzer şirket kaydı önerisiyle)."""
    resolved = ctx.conn.execute(
        "SELECT co.name, count(*) FROM cmdb.cmdb_ci c JOIN ref.core_company co ON co.sys_id = c.manufacturer "  # noqa: S608  # nosec B608
        f"WHERE true {flt} GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT %s", [*fparams, MAX_VALUES]).fetchall()
    unresolved = ctx.conn.execute(
        "SELECT s.conflicts -> '_dropped' -> 'manufacturer' ->> 'value', count(*), "  # noqa: S608  # nosec B608
        "       min(s.conflicts -> '_dropped' -> 'manufacturer' ->> 'reason') "
        "  FROM cmdb.ci_reconciliation_state s JOIN cmdb.cmdb_ci c ON c.sys_id = s.ci_sys_id "
        f" WHERE s.conflicts -> '_dropped' ? 'manufacturer' {flt} GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT %s",
        [*fparams, MAX_VALUES]).fetchall()
    companies = ctx.conn.execute("SELECT name, manufacturer FROM ref.core_company ORDER BY manufacturer DESC, name"
                                 ).fetchall() if unresolved else []
    keys: dict[str, str] = {}
    for name, _maker in companies:  # üretici işaretli kayıt önce: aynı anahtarda o kalır
        keys.setdefault(company_key(name), name)
    out = [{"value": value, "count": n, "reason": reason, "suggestion": _suggest(company_key(value), keys)}
           for value, n, reason in unresolved]
    return {"resolved": [{"name": n, "count": c} for n, c in resolved], "unresolved": out,
            "unresolved_total": sum(x["count"] for x in out),
            "aliases": len(ctx.policy_md.normalization_policy.manufacturers)}
