"""Lisans görevleri (Z1.6b, F3-11, ADR-0071 2. bölüm): hakkı kullanımı karşılamayan ürün ve süresi yaklaşan hak için
politikadaki gruba görev.

* **Açma:** lisans kataloğundaki ürünün durumu "aşım" ya da "hakkı yok" ise ürün başına bir görev; etkin hakkın bitişi
  uyarı süresine girdiyse hak başına bir yenileme görevi. Aynı nedenle tek açık görev (tekillik anahtarı).
* **Kapama:** ``gov.close_license_task`` (göç 0070). Yenileme görevinde kararı işlev verir (hak emekli → iptal, bitiş
  uyarı süresinin dışına çıktı → yenilendi). Ürün görevinde kullanım CMDB'den Python'da hesaplanır; işlev çalışanın
  "giderildi" kararını sabit notla uygular. "Sonuçsuz" (veri eksik) ürünün görevi kapanmaz: eksik veriyle "giderildi"
  denmez.
* **Atama:** politikadaki grup (``tasks.group``, ``ref.sys_user_group`` adı); bulunamazsa atanmamış görev açılır ve
  Görevler sayfasında "atanmamış" olarak görünür.

Görev çalışanı hakları okur, değiştiremez; görev metninde ürün adı, sayılar ve hak numarası vardır (kısıtlı veri değil).
"""
from __future__ import annotations

import logging
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any

import psycopg

from evren_core.controls import breaker_states
from evren_core.licensing import entitlements, product_compliance
from evren_core.metadata import Metadata

log = logging.getLogger("evren.governance.licenses")

ACTOR = "evren:lisans"
INTERVAL_SECONDS = 3600  # haklar ve CMDB saatte bir yeter; süre uyarısı gün ölçeğinde


class LicenseTasks:
    def __init__(self, md: Metadata, event: Any, *, interval: float = INTERVAL_SECONDS) -> None:
        self.md = md
        self.event = event
        self.interval = interval
        self._last = float("-inf")  # hiç çalışmadı: ilk tur makinenin açık kalma süresinden bağımsız
        self.last: dict[str, Any] = {"state": "çalışmadı"}

    def cycle(self, conn: psycopg.Connection[Any], totals: dict[str, int], *, force: bool = False,
              today: date | None = None) -> None:
        pol = self.md.licensing_policy
        if not pol.tasks_enabled or not pol.products:
            self.last = {"state": "kapalı"}
            return
        if not force and time.monotonic() - self._last < self.interval:
            return
        self._last = time.monotonic()
        today = today or datetime.now(UTC).date()
        ents = entitlements(conn)
        products = product_compliance(conn, self.md, ents, today, breaker_states(conn))
        closed, cancelled = self.close(conn, products)
        opened = self.open(conn, products, ents, today)
        totals["license_tasks"] = totals.get("license_tasks", 0) + opened
        totals["license_closed"] = totals.get("license_closed", 0) + closed + cancelled
        self.last = {"state": "ok", "opened": opened, "closed": closed, "cancelled": cancelled,
                     "short": sum(1 for p in products if p["status"] in ("over", "unlicensed"))}

    # ------------------------------------------------------------------ kapama
    def close(self, conn: psycopg.Connection[Any], products: list[dict[str, Any]]) -> tuple[int, int]:
        status = {p["id"]: p["status"] for p in products}
        closed = cancelled = 0
        for task, ref in conn.execute("SELECT sys_id, source_ref FROM gov.task WHERE source = 'license' "
                                      "AND state = 'open' ORDER BY created_at").fetchall():
            pid = ref[8:] if ref.startswith("product:") else None
            # Katalogdan çıkan ürün artık sayılmaz: görev "giderildi" sayılmaz, iptal de edilmez; kişi karar verir
            resolved = pid is not None and status.get(pid) in ("ok", "unused", "not_measurable")
            with conn.transaction():
                out = conn.execute("SELECT gov.close_license_task(%s, %s, %s)",
                                   (task, self.md.licensing_policy.expiry_warn_days, resolved)).fetchone()[0]
            closed += out == "resolved"
            cancelled += out == "cancelled"
        return closed, cancelled

    # ------------------------------------------------------------------ açma
    def open(self, conn: psycopg.Connection[Any], products: list[dict[str, Any]], ents: list[dict[str, Any]],
             today: date) -> int:
        pol = self.md.licensing_policy
        items: list[dict[str, Any]] = []
        for p in products:
            if p["status"] not in ("over", "unlicensed"):
                continue
            gap = -p["delta"]
            unit = p["metric_tr"].lower()
            what = (f"CMDB'de {p['used']} {unit} kullanılıyor, etkin hak {p['rights']}; {gap} {unit} eksik."
                    if p["status"] == "over" else
                    f"CMDB'de {p['used']} {unit} kullanılıyor ama etkin hak girilmemiş.")
            items.append({
                "title": f"Lisans hakkı yetmiyor: {p['label']}"[:160],
                "description": (f"{what} Kullanan CI'lar: Lisanslar → {p['label']} (kapsam {p['scope']}).\n\n"
                                "Yapılacak: satın alma ya da sözleşme kaydını kontrol edin; hak eksikse temin edin ve "
                                "Lisanslar sekmesinde hakkı girin, kullanım fazlaysa gereksiz kurulumları kaldırın. "
                                "Hak kullanımı karşılayınca görev kendiliğinden kapanır.")[:4000],
                "source_ref": f"product:{p['id']}", "dedup_key": f"license:product:{p['id']}",
                "due": pol.task_due_days})
        warn_until = today + timedelta(days=pol.expiry_warn_days)
        labels = {p["id"]: p["label"] for p in products}
        for e in ents:
            if e["state"] != "active" or not e["end_date"] or e["end_date"] > warn_until or e["end_date"] < today:
                continue
            left = (e["end_date"] - today).days
            items.append({
                "title": f"Lisans hakkının süresi bitiyor: {e['number']} {e['display_name']}"[:160],
                "description": (f"{labels.get(e['product'], e['product'])} hakkı ({e['purchased_rights']} adet) "
                                f"{e['end_date'].isoformat()} tarihinde bitiyor ({left} gün). Tedarikçi "
                                f"{e['supplier'] or '—'}, sözleşme {e['contract'] or '—'}.\n\n"
                                "Yapılacak: yenileme kararını verin. Yenilendiyse Lisanslar sekmesinde hakkın bitiş "
                                "tarihini güncelleyin; yenilenmeyecekse hakkı emekliye ayırın. İkisinde de görev "
                                "kendiliğinden kapanır.")[:4000],
                "source_ref": f"expiring:{e['sys_id']}", "dedup_key": f"license:expiring:{e['sys_id']}",
                "due": max(1, min(pol.task_due_days, left))})
        if not items:
            return 0
        group = None
        if pol.task_group:
            row = conn.execute("SELECT sys_id FROM ref.sys_user_group WHERE name = %s AND coalesce(active, true) "
                               "ORDER BY sys_id LIMIT 1", (pol.task_group,)).fetchone()
            group = row[0] if row else None
        ch = conn.execute("SELECT name, kind FROM gov.task_channel WHERE lifecycle = 'active' AND is_default").fetchone()
        if ch is None:
            log.warning("lisans görevleri: etkin varsayılan görev kanalı yok")
            return 0
        opened = 0
        now = datetime.now(UTC)
        for it in items:
            with conn.transaction():
                row = conn.execute(
                    """INSERT INTO gov.task (kind, title, description, assignee_group, assignee_basis, due_at, source,
                                             source_ref, dedup_key, channel, delivery_status, created_by)
                       VALUES ('finding', %s, %s, %s, %s, %s, 'license', %s, %s, %s, %s, %s)
                       ON CONFLICT (dedup_key) WHERE state = 'open' AND dedup_key IS NOT NULL DO NOTHING
                       RETURNING sys_id""",
                    (it["title"], it["description"], group, "support_group" if group else "unassigned",
                     now + timedelta(days=it["due"]), it["source_ref"], it["dedup_key"], ch[0],
                     "not_needed" if ch[1] == "evren" else "pending", ACTOR)).fetchone()
                if row is not None:
                    self.event(conn, row[0], "created", {"via": "license", "ref": it["source_ref"],
                                                         "basis": "support_group" if group else "unassigned"})
                    opened += 1
        return opened
