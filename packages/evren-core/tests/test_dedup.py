"""Mükerrer CI giderme kuralları (D1.2b, F1-43, ADR-0094)."""
from __future__ import annotations

from datetime import UTC, datetime

from evren_core.dedup import (
    NOT_CARRIED,
    MergeSide,
    blockers,
    link_blockers,
    manual_carry,
    manual_kept,
    prior_lifecycle,
    recommend_main,
    restore_lifecycle,
    side_from_row,
    strong_keys_of,
    summary_tr,
)
from evren_core.staleness import RETIRED_VALUES

A = "a" * 32
B = "b" * 32
T1 = datetime(2025, 1, 1, tzinfo=UTC)
T2 = datetime(2026, 1, 1, tzinfo=UTC)


def side(sys_id: str = A, **kw: object) -> MergeSide:
    base: dict[str, object] = {"sys_class_name": "cmdb_ci_linux_server", "family": "server", "name": sys_id[:3]}
    base.update(kw)
    return MergeSide(sys_id, **base)  # type: ignore[arg-type]


def codes(main: MergeSide, dup: MergeSide) -> list[str]:
    return [b.code for b in blockers(main, dup)]


def test_iki_temiz_ci_birlestirilebilir():
    assert blockers(side(A), side(B)) == []


def test_ayni_ci_tek_engel():
    assert codes(side(A), side(A, duplicate_of=B)) == ["ayni_ci"]


def test_zaten_birlestirilmis_ve_ana_ci_mukerrer():
    assert codes(side(A), side(B, duplicate_of="c" * 32)) == ["zaten_birlestirildi"]
    assert codes(side(A, duplicate_of="c" * 32), side(B)) == ["ana_ci_mukerrer"]


def test_emekli_ana_ci_olamaz_ama_emekli_mukerrer_birlestirilebilir():
    assert codes(side(A, retired=True), side(B)) == ["ana_ci_emekli"]
    assert codes(side(A), side(B, retired=True)) == []


def test_farkli_tur_engellenir_tur_bilinmiyorsa_engellenmez():
    assert codes(side(A, family="server"), side(B, family="vm")) == ["tur_farkli"]
    assert codes(side(A, family=""), side(B, family="vm")) == []


def test_seri_ve_uuid_celiskisi_iki_ayri_nesnedir():
    a = side(A, strong_keys={"serial": frozenset({"SN1"}), "uuid": frozenset({"U1"})})
    b = side(B, strong_keys={"serial": frozenset({"SN2"}), "uuid": frozenset({"U2"})})
    assert codes(a, b) == ["serial_celiski", "uuid_celiski"]
    msg = blockers(a, b)[0].message
    assert "SN1" in msg and "SN2" in msg and "Ayır" in msg


def test_iki_musterinin_ci_si_birlestirilmez_saglayici_ile_musteri_birlestirilebilir():
    """T1.3 (ADR-0102): farklı müşterilerin CI'ları tek kayda birleşmez; sağlayıcının (müşterisiz) CI'ı müşterininkiyle
    birleştirilebilir (paylaşılan araçla açılmış mükerrer)."""
    a = side(A, customer="c" * 32, customer_name="Anadolu")
    b = side(B, customer="d" * 32, customer_name="Bora")
    assert codes(a, b) == ["musteri_farkli"]
    assert "Anadolu / Bora" in blockers(a, b)[0].message
    assert codes(a, side(B)) == [] and codes(side(A), b) == []
    assert codes(a, side(B, customer="c" * 32)) == []


def test_ortak_anahtar_veya_tek_tarafli_anahtar_celiski_degildir():
    a = side(A, strong_keys={"serial": frozenset({"SN1", "SN2"})})
    assert codes(a, side(B, strong_keys={"serial": frozenset({"SN2"})})) == []
    assert codes(a, side(B)) == []  # mükerrerde seri yok: çelişki yok (ad tek başına kimlik değildir; karar insanın)


def test_engel_json_bicimi():
    assert blockers(side(A), side(A))[0].as_json() == {"code": "ayni_ci", "message": "Bir CI kendisiyle birleştirilemez."}


def test_oneri_once_servicenow_sonra_iliski_sonra_en_eski():
    a, b = side(A, relations=9, created=T1), side(B, in_servicenow=True, relations=1, created=T2)
    assert recommend_main(a, b)[0].sys_id == B and recommend_main(a, b)[1] == "servicenow"
    a, b = side(A, relations=2, created=T1), side(B, relations=5, created=T2)
    assert recommend_main(a, b)[:2] == (b, "relations")
    a, b = side(A, created=T2), side(B, created=T1)
    assert recommend_main(a, b)[:2] == (b, "oldest")
    assert recommend_main(side(B), side(A))[:2] == (side(A), "first")


def test_oneri_simetrik():
    a, b = side(A, relations=3), side(B, relations=1)
    assert recommend_main(a, b)[0] == recommend_main(b, a)[0] == a
    assert "ilişki" in recommend_main(a, b)[2]


def test_elle_degerin_aktarimi_yalniz_ana_ci_bossa():
    dup = {"owned_by": "u1", "support_group": "g1", "comments": "", "short_description": "eski not",
           "install_status": 7, "attested": True, "name": "eski-ad"}
    main = {"owned_by": None, "support_group": "g2", "short_description": None}
    assert manual_carry(dup, main) == {"owned_by": "u1", "short_description": "eski not"}
    assert manual_kept(dup, main) == ["support_group"]


def test_aynı_deger_korunan_sayilmaz_ve_sistem_alani_tasinmaz():
    assert manual_kept({"support_group": "g1"}, {"support_group": "g1"}) == []
    assert set(RETIRED_VALUES) <= NOT_CARRIED and "duplicate_of" in NOT_CARRIED
    assert manual_carry({"duplicate_of": A, "life_cycle_stage": "Operational"}, {}) == {}


def test_yasam_dongusu_geri_alma():
    prior = prior_lifecycle({"install_status": 1, "owned_by": "u1"})
    assert prior == {"life_cycle_stage": None, "life_cycle_stage_status": None, "install_status": 1,
                     "operational_status": None}
    retired = {"owned_by": "u1", **RETIRED_VALUES}
    assert restore_lifecycle(retired, prior) == {"owned_by": "u1", "install_status": 1}


def test_geri_almada_sonradan_degisen_yasam_dongusune_dokunulmaz():
    after = {**RETIRED_VALUES, "install_status": 3}  # birleştirmeden sonra biri elle değiştirdi
    out = restore_lifecycle(after, prior_lifecycle({}))
    assert out == {"install_status": 3}


def test_ozet_cumlesi():
    s = summary_tr(main="web01", duplicate="web01-eski", links=2, relations=3, dependents=0, carried=1)
    assert s == ("2 kaynak kaydı web01 CI'ına taşındı; 3 ilişki yeniden bağlandı; 1 elle girilmiş değer aktarıldı; "
                 "web01-eski emekliye ayrıldı ve mükerrer olarak işaretlendi.")


def test_satirdan_taraf():
    row = {"sys_id": A, "sys_class_name": "cmdb_ci_linux_server", "name": "web01", "duplicate_of": None,
           "retired": False, "sys_created_on": T1, "family": "server", "relations": 4, "in_servicenow": True,
           "keys": {"serials": ["SN1"], "uuids": [], "names": ["web01"]}}
    s = side_from_row(row)
    assert s.strong_keys == {"serial": frozenset({"SN1"}), "uuid": frozenset()}
    assert (s.family, s.relations, s.in_servicenow, s.created) == ("server", 4, True, T1)
    assert side_from_row({**row, "keys": None, "family": None}).family == ""


# --------------------------------------------------------------------------- kuyrukta bağlama engeli (Q2, ADR-0111)
def _keys(serial: set[str] | None = None, uuid: set[str] | None = None) -> dict[str, frozenset[str]]:
    return {"serial": frozenset(serial or ()), "uuid": frozenset(uuid or ())}


def test_kuyrukta_bagi_baska_kaynagin_farkli_serisi_engeller():
    out = link_blockers(_keys({"SN2"}), [("vCenter", _keys({"SN1"})), ("Zabbix", _keys())])
    assert [b.code for b in out] == ["serial_celiski"]
    assert "SN2" in out[0].message and "vCenter: SN1" in out[0].message and "Zabbix" not in out[0].message


def test_kuyrukta_ortak_deger_tek_tarafli_deger_ve_bos_hedef_engel_degildir():
    assert link_blockers(_keys({"SN1"}), [("vCenter", _keys({"SN1", "SN9"})), ("BMC", _keys({"SN7"}))]) == []
    assert link_blockers(_keys(), [("vCenter", _keys({"SN1"}))]) == []
    assert link_blockers(_keys({"SN1"}), []) == []  # hedefi bildiren başka kayıt yok (ör. askıdaki tek kaynak)


def test_kuyrukta_uuid_celiskisi_ayri_engel():
    out = link_blockers(_keys(uuid={"u1"}), [("vCenter", _keys(uuid={"u2"}))])
    assert [b.code for b in out] == ["uuid_celiski"]


def test_kaynak_kaydi_satirindan_guclu_anahtarlar_normallesir():
    row = {"data_source": "BMC", "source_key": "k", "class_hint": "cmdb_ci_linux_server",
           "attributes": {"serial_number": " sn-001 "}, "lookup": {"serial_numbers": ["SN-002"]}, "external_ids": {}}
    keys = strong_keys_of(row)
    assert keys["serial"] == frozenset({"SN-001", "SN-002"})  # kimlik motorunun normalleştirmesi (büyük harf, boşluk)
    assert strong_keys_of({"attributes": {}}) == {"serial": frozenset(), "uuid": frozenset()}
