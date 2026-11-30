"""Yük testi aracı (F1-20, tools/load_test.py) küçük ölçekte: gerçek uzlaştırıcıyla, test işlemi içinde (geri alınır).

Tam ölçek ölçümü bu testin işi değildir (docs/12); burada aracın aşamalarının ve bütünlük denetiminin doğru çalıştığı
sınanır: her sentetik nesne tek CI, günlük tekrar "değişmedi" yolundan, %5 değişiklik yalnız değişen kayıtları
uzlaştırır. Paralel çalışan yolu ayrı bağlantı gerektirdiği için burada değil, aracın kendisinde sınanır (bütünlük
denetimi raporda).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import load_test as lt


def test_small_scale_phases_are_consistent(as_reconciler, metadata):
    out = lt.phase_ingest(as_reconciler, metadata, 30, 50, lambda _m: None, batch=5, workers=1)
    assert out["integrity"] == {"ci_count": 80, "expected": 80, "duplicate_names": 0, "open_queue": 0, "ok": True}
    sn = out["servicenow_import"]
    assert sn["outcomes"] == {"ServiceNow": {"linked": 27 + 30}}  # sunucuların %90'ı, ağ cihazlarının %60'ı
    day1 = out["day1_concurrent"]["outcomes"]
    assert sum(day1["BMC"].values()) == 30 and sum(day1["NNMi"].values()) == 50
    # ServiceNow'da olmayan 3 sunucu ve 20 ağ cihazı birinci gün, ilk gören kaynakla açılır (hangisi önce gelirse)
    assert sum(o.get("new", 0) for o in day1.values()) == 3 + 20
    assert out["rerun_unchanged"]["outcomes"] == {"Zabbix": {"unchanged": 30 + 25}}  # 30 sunucunun hepsi (i % 100 < 85)
    assert out["rerun_changed_5pct"]["outcomes"] == {"BMC": {"linked": 2, "unchanged": 28}}  # i % 20 == 0
    assert out["day1_concurrent"]["retries"] == 0


def test_partition_is_stable_and_spreads_keys():
    now = datetime(2026, 11, 30, tzinfo=UTC)
    runs = {s: uuid.uuid4() for s in ("ServiceNow", "BMC", "Zabbix", "Defender")}
    recs = lt.server_records(200, runs, now)["BMC"]
    parts = [lt._partition(r, 4) for r in recs]
    assert parts == [lt._partition(r, 4) for r in recs]  # aynı anahtar hep aynı bölüme
    assert set(parts) == {0, 1, 2, 3} and min(parts.count(k) for k in range(4)) > 25
