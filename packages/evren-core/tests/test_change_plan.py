"""Değişiklik planı taslağı (Z1.10, F3-09, ADR-0075): kurallı bölümler, uygulama sırası, en yakın uygun pencere,
bilinmeyenler, ServiceNow planlama alanları ve düz metin."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from evren_core.change_plan import SN_FIELDS, Group, PlanInput, Service, Target, draft, next_free

TZ = timezone(timedelta(hours=3))
T0 = datetime(2027, 2, 10, 22, 0, tzinfo=TZ)
WIN = (T0, T0 + timedelta(hours=4))


def _inp(**kw):
    base = dict(change_type="normal", window=WIN,
                targets=[Target("a" * 32, "web-01", "Linux sunucu", support_group="Linux Ekibi", owner="Ayşe Kaya",
                                sources=("Keşif",), services=1)],
                risk_level="medium", risk_level_tr="Orta", risk_factors=[("impact", "1 hizmet etkilenir.")],
                approval_required=True, approval_groups=["CAB"], approval_text="Orta riskte onay gerekir: CAB.")
    base.update(kw)
    return PlanInput(**base)


def _sec(plan, sid):
    return [i.text for s in plan.sections if s.id == sid for i in s.items]


def test_next_free_skips_busy_spans_forward_only():
    busy = [(T0 - timedelta(hours=1), T0 + timedelta(hours=2)), (T0 + timedelta(hours=3), T0 + timedelta(hours=8))]
    assert next_free(WIN, busy) == (T0 + timedelta(hours=8), T0 + timedelta(hours=12))
    assert next_free(WIN, []) == WIN
    assert next_free(WIN, [(T0, T0 + timedelta(days=90))]) is None  # ufuk içinde yok


def test_redundant_group_gets_an_order_and_avoidable_outage_is_explained():
    plan = draft(_inp(
        targets=[Target("a" * 32, "db-01", "Linux sunucu", support_group="DBA"),
                 Target("b" * 32, "db-02", "Linux sunucu", support_group="DBA")],
        services=[Service("c" * 32, "Ödeme", "down", "1 - most critical", True, "Ali Veli", "Ödeme Ekibi", avoidable=True)],
        groups=[Group("d" * 32, "db-kume", 3, 2, 2)]))
    assert "1 hizmet kesilir (uygulama sırasına uyulursa kesilmez)" in plan.summary
    order = _sec(plan, "sira")
    assert "aynı anda en çok 1 üye" in order[0] and "toplam 3, en az 2" in order[0]
    assert any("Uygulama sırasına uyulursa kesilmez" in t for t in _sec(plan, "etki"))
    assert not any("bakım duyurusu" in t for t in _sec(plan, "on-kontrol"))  # sırayla kesinti yok
    roles = {(n["role"], n["name"]) for n in plan.notify}
    assert roles == {("Uygulayan", "DBA"), ("Etkilenen", "Ödeme Ekibi"), ("Etkilenen", "Ali Veli"), ("Onaylayan", "CAB")}
    # Bütün üyeler gerekli: herhangi bir bakım grubu düşürür
    both = draft(_inp(groups=[Group("d" * 32, "genis-kume", 4, 2, 1)]))
    assert "değişiklikteki 2 üye birlikte alınabilir" in _sec(both, "sira")[0]
    tight = draft(_inp(groups=[Group("d" * 32, "tek-kume", 2, 1, 2)]))
    assert "hepsi çalışmalı" in _sec(tight, "sira")[0]


def test_freeze_and_collision_suggest_the_nearest_free_window():
    freeze = [("Yıl sonu", T0 - timedelta(days=1), T0 + timedelta(hours=6))]
    plan = draft(_inp(freeze=freeze, collisions=[("CHG0001", "aynı CI", (T0 + timedelta(hours=6),
                                                                         T0 + timedelta(hours=7)))]))
    timing = _sec(plan, "zamanlama")
    assert any("Dondurma dönemiyle örtüşüyor: Yıl sonu" in t for t in timing)
    assert any(t.startswith("Çakışan değişiklik: CHG0001, aynı CI") for t in timing)
    assert plan.suggested_window == (T0 + timedelta(hours=7), T0 + timedelta(hours=11))
    assert any("en yakın aynı süreli pencere: 11.02.2027 05:00" in t for t in timing)
    calm = draft(_inp(freeze=[("Başka", T0 + timedelta(days=5), T0 + timedelta(days=6))]))
    assert calm.suggested_window is None and any("örtüşmüyor" in t for t in _sec(calm, "zamanlama"))
    no_window = draft(_inp(window=None))
    assert any("Planlı pencere seçilmedi" in t for t in _sec(no_window, "zamanlama"))
    assert not any("son an" in t for t in _sec(no_window, "geri-donus"))


def test_prechecks_unknowns_and_honest_empty_impact():
    plan = draft(_inp(targets=[Target("a" * 32, "eski-01", "Linux sunucu", stale=True, unauthorized_recent=2,
                                      open_anomalies=1)],
                      unlinked=["eski-01"], services_no_criticality=1, targets_hidden=1, services_hidden=2))
    pre = _sec(plan, "on-kontrol")
    assert any("Kayıt güncel olmayabilir" in t for t in pre) and any("eski-01 (2)" in t for t in pre)
    assert any("Açık anomalisi" in t for t in pre) and any("Destek grubu girilmemiş" in t for t in pre)
    assert any("görme yetkiniz dışında" in t for t in _sec(plan, "kapsam"))
    assert "2 hizmet daha etkilenir (görme yetkiniz dışında)" in plan.summary
    assert any("iş kritikliği girilmemiş" in t for t in _sec(plan, "bilinmeyen"))
    assert any("gözleyen bir keşif kaynağı yok" in t for t in _sec(plan, "dogrulama"))
    unknown = draft(_inp(targets=[Target("a" * 32, "yalniz", "Linux sunucu")], unlinked=["yalniz"]))
    assert "etki bilinmiyor" in unknown.summary and "Etki bilinmiyor" in _sec(unknown, "etki")[0]
    clean = draft(_inp())
    assert _sec(clean, "on-kontrol") == ["Evren'in bildiği bir engel yok: veri güncel, yakın geçmişte yetkisiz "
                                         "değişiklik ve açık anomali yok."]


def test_service_target_and_text_outputs():
    plan = draft(_inp(title="  Ödeme sürümü  ", targets=[
        Target("a" * 32, "Ödeme", "İş hizmeti", owner="Ali Veli", is_service=True)]))
    assert plan.title == "Ödeme sürümü — değişiklik planı taslağı"
    assert "değişiklik 1 hizmetin kendisine dokunur" in plan.summary
    assert _sec(plan, "etki")[0].startswith("Doğrudan: Ödeme")
    assert set(plan.servicenow) == set(SN_FIELDS)
    assert plan.servicenow["backout_plan"].endswith("Geri dönüş adımları: [ekip yazar]")
    assert plan.servicenow["justification"].startswith("[Değişikliğin iş gerekçesini yazın.]")
    text = plan.text
    assert "EVREN'İN BİLMEDİKLERİ" in text and "RİSK: ORTA" in text and "[ ] Geri dönüş adımlarını" in text
    doc = plan.to_json()
    assert doc["text"] == text and doc["sections"][0]["id"] == "kapsam" and doc["suggested_window"] is None
