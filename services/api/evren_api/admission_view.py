"""CMDB'ye alma politikası (V1, F1-50, ADR-0103): alınmayan kayıtlar ve etki provası (API tarafı).

Karar çekirdekte tektir (``evren_core.admission.decide``): uzlaştırıcı yeni CI açmadan önce, prova ise politikanın
yeni hâliyle aynı işlevi çağırır. Prova yazmaz:

* **Bekleyenler:** bugün bekletilen kayıtlardan kaçı yeni politikayla alınır (görev çalışanı en geç 10 dakikada
  yeniden değerlendirir), kaçı beklemeye devam eder.
* **CI'ı olanlar:** bugün bir CI'a bağlı kayıtlardan kaçı yeni kurala uyar. Kural yalnız bundan sonra açılacak CI'lar
  için geçerlidir: bu CI'lar emekliye ayrılmaz, silinmez (kural 3 ve 4). Son 30 günde CI açmış olanlar ayrıca sayılır:
  kural o zaman yürürlükte olsaydı açılmayacak CI'lar (kuralın gelecekteki etkisinin göstergesi).
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from evren_core.admission import decide

from .deps import Ctx

__all__ = ["admission_notes", "held_rows"]

#: Provada bakılan en çok kayıt (bekleyen ve CI'ı olan ayrı ayrı); aşılırsa sayılar alt sınırdır ve bu yazılır
MAX_PREVIEW_ROWS = 50_000


def held_rows(ctx: Ctx, limit: int = MAX_PREVIEW_ROWS) -> list[tuple[Any, ...]]:
    """Bekletilen kayıtlar (etkin ya da görülmeyen kaynak kaydı): kaynak, sınıf, öznitelikler, ilk görülme."""
    return ctx.conn.execute(
        """SELECT sr.data_source, sr.class_hint, sr.attributes, sr.first_seen
             FROM ingest.admission_hold h JOIN ingest.source_record sr USING (data_source, source_key)
            WHERE sr.status IN ('active', 'missing') ORDER BY h.first_held LIMIT %s""", (limit,)).fetchall()


def _linked_rows(ctx: Ctx, classes: list[str], limit: int) -> list[tuple[Any, ...]]:
    if not classes:
        return []
    return ctx.conn.execute(
        """SELECT sr.data_source, sr.class_hint, sr.attributes, sr.first_seen,
                  c.sys_created_on >= now() - interval '30 days'
             FROM ingest.identity_link l
             JOIN ingest.source_record sr ON sr.data_source = l.data_source AND sr.source_key = l.source_key
             JOIN cmdb.cmdb_ci c ON c.sys_id = l.ci_sys_id
            WHERE l.active AND sr.class_hint = ANY(%s) LIMIT %s""", (classes, limit)).fetchall()


def admission_notes(ctx: Ctx, before: Any, after: Any, out: dict[str, Any]) -> None:
    """Politika provası (``policy_view``): bekleyenlerden alınacaklar ve CI'ı olup yeni kurala uyanlar."""
    rules_b, rules_a = before.admission_rules, after.admission_rules
    reg, hierarchy = after.sources, after.hierarchy
    now = datetime.now(UTC)

    def held(rules: Any, ds: str, cls: str, attrs: Any, first: datetime | None, at: datetime) -> bool:
        d = decide(rules, cls=cls, role=reg.role_of(ds) if ds in reg.sources else None, attributes=attrs or {},
                   first_seen=first or at, now=at, hierarchy=hierarchy)
        return d is not None

    rows = held_rows(ctx)
    admit = sum(1 for ds, cls, attrs, first in rows if not held(rules_a, ds, cls, attrs, first, now))
    if rows:
        out["notes"].append(f"Bekletilen {len(rows)} kayıttan {admit} kayıt alınır (görev çalışanı en geç 10 dakika içinde "
                            f"yeniden değerlendirir), {len(rows) - admit} kayıt beklemeye ya da dışarıda kalmaya devam eder.")
        out["affected"] += admit
    classes = sorted({c for r in rules_a if r.enabled and r.cls in hierarchy
                      for c in hierarchy.descendants(r.cls) | {r.cls}})
    linked = _linked_rows(ctx, classes, MAX_PREVIEW_ROWS)
    # CI açıldığı andaki karar: bekleme kuralına uyan kayıt da o an bekletilirdi
    new_match = [recent for ds, cls, attrs, first, recent in linked
                 if held(rules_a, ds, cls, attrs, first, first or now)
                 and not held(rules_b, ds, cls, attrs, first, first or now)]
    if new_match:
        recent = sum(1 for r in new_match if r)
        out["notes"].append(f"Yeni kurallara uyan {len(new_match)} kayıt bugün bir CI'a bağlı ({recent} tanesi son 30 günde CI "
                            "açtı): bu CI'lar emekliye ayrılmaz ve silinmez; kural yalnız bundan sonra açılacak CI'lar için "
                            "geçerlidir. Gereksizse eskime ya da elle emeklilikle karar verin.")
        out["affected"] += len(new_match)
    if len(rows) >= MAX_PREVIEW_ROWS or len(linked) >= MAX_PREVIEW_ROWS:
        out["notes"].append(f"Prova ilk {MAX_PREVIEW_ROWS} kayda baktı; sayılar alt sınırdır.")
    if not rows and not new_match:
        out["notes"].append("Bugün bekletilen kayıt yok ve CI'ı olan kayıtlardan yeni kurallara uyan yok; kurallar bundan "
                            "sonra gelen kayıtlara uygulanır.")
    out["notes"].append("Uzlaştırıcı ve alım yeni politikayı en geç 30 saniye içinde kullanır.")
