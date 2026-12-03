"""CI ayrıntısında ağ ve sertifika (C1.5, F1-36, ADR-0086).

* **Ağ:** CI'ın VLAN üyeliği (VLAN → CI ``Members::Member of`` ilişkisi) ve IP adresini içeren en dar alt ağ (VLAN'ın
  ``subnet`` alanı ya da IP ağı). Ağın kullanım amacı yoksa onu içeren VLAN'ınki alınır; o da yoksa "girilmemiş" denir.
  Kalite kuralı (``network_mismatch``) aynı tanımı kullanır, ama yalnız amacı bilinen ağlar arasından seçer.
* **Ağ adaptörleri (C1.9e, ADR-0091):** CI'ın emekli olmayan ağ adaptörlerinin (``cmdb_ci`` alanı bu CI) IP adresleri
  de sayılır; her adres için en dar ağ. Önce üyelik, sonra CI'ın kendi adresi, sonra adaptörler (adaptör adıyla).
* **Sertifika:** sertifika CI'ında geçerlilik ve kalan gün; başka CI'da onun kullandığı sertifikalar (ilişkinin iki
  yönü: keşif tipi ters yazabilir). "Bitiyor" eşiği etkin sertifika kuralının gün sayısıdır (yoksa 30).
* Görülemeyen ağ ve sertifika adı gösterilmez (ADR-0054).
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from evren_core.governance import NOT_RETIRED_SQL, not_retired_sql
from evren_core.quality import ADAPTER_CLASS, CERTIFICATE_CLASS, CONTAINS_TYPE, MEMBER_TYPE, NETWORK_CLASSES, VLAN_CLASS

from .deps import Ctx

DEFAULT_WARN_DAYS = 30
MAX_CERTS = 20
MAX_NETWORKS = 8
MAX_ADAPTERS = 64

_NETS = """WITH nets AS (
  SELECT n.sys_id, n.name, n.sys_class_name, n.class_attributes->>'vlan_id' AS vlan_id,
         n.class_attributes->>'subnet' AS subnet, meta.try_inet(n.class_attributes->>'subnet') AS net,
         coalesce(nullif(n.used_for, ''), (SELECT v.used_for FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_ci v ON v.sys_id = r.parent
                     WHERE r.child = n.sys_id AND v.sys_class_name = ANY(%(vlans)s) AND coalesce(v.used_for, '') <> ''
                       AND r.type IN (SELECT sys_id FROM cmdb.cmdb_rel_type WHERE name = %(contains)s)
                     ORDER BY v.name LIMIT 1)) AS purpose,
         ref.customer_of(n.company::text) AS customer
    FROM cmdb.cmdb_ci n
   WHERE n.sys_class_name = ANY(%(nets)s) AND {live_n}),
ips AS (
  SELECT meta.try_inet(%(ip)s::text) AS ip, %(ip)s::text AS ip_text, NULL::text AS adapter, 0 AS ord
  UNION ALL
  (SELECT meta.try_inet(a.ip_address), a.ip_address::text, coalesce(nullif(a.name, ''), a.mac_address)::text, 1
     FROM cmdb.cmdb_ci a
    WHERE a.class_attributes ? 'cmdb_ci' AND (a.class_attributes->>'cmdb_ci') = %(ci)s
      AND a.sys_class_name = ANY(%(adapters)s) AND {live_a}
      AND coalesce(a.ip_address, '') <> ''
    ORDER BY a.name LIMIT %(max_adapters)s))
SELECT * FROM (
  SELECT n.sys_id, n.name, n.sys_class_name, n.vlan_id, n.subnet, n.purpose, true AS rel, 0 AS ord,
         NULL::text AS ip, NULL::text AS adapter FROM nets n
   WHERE EXISTS (SELECT 1 FROM cmdb.cmdb_rel_ci m WHERE m.parent = n.sys_id AND m.child = %(ci)s
                    AND m.type IN (SELECT sys_id FROM cmdb.cmdb_rel_type WHERE name = %(member)s))
  UNION ALL
  (SELECT DISTINCT ON (i.ip) n.sys_id, n.name, n.sys_class_name, n.vlan_id, n.subnet, n.purpose, false AS rel,
          i.ord, i.ip_text, i.adapter
     FROM ips i JOIN nets n ON i.ip <<= n.net
      -- müşteri kapsamında (T1.3, ADR-0102): yalnız CI'ın müşterisinin ya da sağlayıcının (paylaşılan) ağı
      AND (n.customer IS NULL
           OR n.customer = (SELECT ref.customer_of(c.company::text) FROM cmdb.cmdb_ci c WHERE c.sys_id = %(ci)s))
    ORDER BY i.ip, masklen(n.net) DESC, (n.sys_class_name = ANY(%(vlans)s)) DESC, n.name, i.ord)) x
ORDER BY x.rel DESC, x.ord, x.adapter NULLS FIRST, x.name LIMIT %(limit)s""".replace(
    "{live_n}", not_retired_sql("n")).replace("{live_a}", not_retired_sql("a"))  # emeklinin tek tanımı (C1.10)


def _classes(md: Any, roots: tuple[str, ...]) -> list[str]:
    return sorted({c for r in roots if r in md.hierarchy for c in md.hierarchy.descendants(r) | {r}})


def ci_network(ctx: Ctx, sys_id: str, doc: dict[str, Any]) -> list[dict[str, Any]]:
    """CI'ın ağları: önce VLAN üyelikleri, sonra IP adresini içeren en dar ağ, sonra ağ adaptörlerinin adreslerini
    içeren en dar ağlar (aynı ağ bir kez; ilk bulunuş yolu yazılır). Ağ sınıfındaki CI için boş."""
    md = ctx.state.metadata
    nets = _classes(md, NETWORK_CLASSES)
    if not nets or doc.get("sys_class_name") in nets:
        return []
    rows = ctx.conn.execute(_NETS, {"vlans": _classes(md, (VLAN_CLASS,)), "contains": CONTAINS_TYPE, "nets": nets,
                                    "ci": sys_id, "member": MEMBER_TYPE, "ip": doc.get("ip_address") or "",
                                    "adapters": _classes(md, (ADAPTER_CLASS,)) or [ADAPTER_CLASS],
                                    "max_adapters": MAX_ADAPTERS, "limit": MAX_NETWORKS * 2}).fetchall()
    if not rows:
        return []
    shown = ctx.readable_cis([r[0] for r in rows])
    pres = ctx.state.presenter
    out, seen = [], set()
    for sid, name, cls, vlan_id, subnet, purpose, rel, _ord, ip, adapter in rows:
        if sid in seen or sid not in shown:
            continue
        seen.add(sid)
        out.append({"sys_id": sid, "name": name or "(adsız)", "class": cls, "class_label": pres.class_label(cls),
                    "vlan_id": vlan_id, "subnet": subnet, "used_for": purpose,
                    "used_for_label": pres.choice("used_for", purpose) if purpose else None,
                    "how": "relation" if rel else "adapter" if adapter else "subnet",
                    "ip": ip if not rel else None, "adapter": adapter})
    return out[:MAX_NETWORKS]


def _warn_days(ctx: Ctx) -> int:
    row = ctx.conn.execute("SELECT max((params->>'days')::int) FROM insight.quality_rule "
                           "WHERE check_kind = 'certificate_expiry' AND state = 'active'").fetchone()
    return int(row[0]) if row and row[0] is not None else DEFAULT_WARN_DAYS


def _state(valid_to: Any, now: datetime, warn: int) -> tuple[int | None, str]:
    if not valid_to:
        return None, "unknown"
    try:
        end = datetime.fromisoformat(str(valid_to))
    except ValueError:
        return None, "unknown"
    end = end if end.tzinfo else end.replace(tzinfo=UTC)
    days = int((end - now).total_seconds() // 86400)
    return days, "expired" if end <= now else "expiring" if days <= warn else "valid"


STATE_TR = {"expired": "Süresi doldu", "expiring": "Süresi doluyor", "valid": "Geçerli", "unknown": "Bitiş bilinmiyor"}


def ci_certificates(ctx: Ctx, sys_id: str, cls: str, doc: dict[str, Any]) -> dict[str, Any] | None:
    """Sertifika CI'ında ``{"self": …}``; başka CI'da kullandığı sertifikalar ``{"used": […]}``; ikisi de yoksa ``None``."""
    md = ctx.state.metadata
    if CERTIFICATE_CLASS not in md.hierarchy:
        return None
    certs = _classes(md, (CERTIFICATE_CLASS,))
    now, warn = datetime.now(UTC), _warn_days(ctx)
    if cls in certs:
        attrs = doc.get("class_attributes") or {}
        days, state = _state(attrs.get("valid_to"), now, warn)
        # Kullanan sayısı sertifika kuralının bulgusuyla aynı (emekli kullanan sayılmaz; C1.10)
        users = ctx.conn.execute(f"""SELECT count(DISTINCT u.sys_id) FROM cmdb.cmdb_rel_ci r
                                       JOIN cmdb.cmdb_ci u ON u.sys_id = CASE WHEN r.parent = %s THEN r.child ELSE r.parent END
                                      WHERE (r.parent = %s OR r.child = %s) AND u.sys_id <> %s
                                        AND {not_retired_sql('u')}""",  # noqa: S608  # nosec B608 - sabit koşul
                                 (sys_id, sys_id, sys_id, sys_id)).fetchone()[0]
        return {"self": {"cn": attrs.get("subject_common_name"), "issuer": attrs.get("issuer_common_name"),
                         "valid_from": attrs.get("valid_from"), "valid_to": attrs.get("valid_to"), "days_left": days,
                         "state": state, "state_tr": STATE_TR[state], "users": users}, "warn_days": warn}
    rows = ctx.conn.execute(
        """SELECT DISTINCT c.sys_id, c.name, c.class_attributes->>'subject_common_name', c.class_attributes->>'valid_to'
             FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_ci c ON c.sys_id = CASE WHEN r.parent = %s THEN r.child ELSE r.parent END
            WHERE (r.parent = %s OR r.child = %s) AND c.sys_class_name = ANY(%s) AND {live_c}
            LIMIT %s""".replace("{live_c}", NOT_RETIRED_SQL), (sys_id, sys_id, sys_id, certs, MAX_CERTS)).fetchall()
    if not rows:
        return None
    shown = ctx.readable_cis([r[0] for r in rows])
    used = []
    for sid, name, cn, valid_to in rows:
        if sid not in shown:
            continue
        days, state = _state(valid_to, now, warn)
        used.append({"sys_id": sid, "name": name or "(adsız)", "cn": cn, "valid_to": valid_to, "days_left": days,
                     "state": state, "state_tr": STATE_TR[state]})
    order = {"expired": 0, "expiring": 1, "unknown": 2, "valid": 3}
    used.sort(key=lambda u: (order[u["state"]], u["days_left"] if u["days_left"] is not None else 10**6, u["name"]))
    return {"used": used, "warn_days": warn} if used else None
