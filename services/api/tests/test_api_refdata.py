"""Referans verilerinin panelden yönetimi (C1.8b, ADR-0090) ve ana veri yetkisi (M1.1, F1-44, ADR-0098).

Ana veri Evren'de oluşturulmaz ve değiştirilmez (kural 13): grup, şirket, departman ve maliyet merkezi salt okunurdur
(409 ``ana_veri_kaynakta``); ADR-0090 döneminden kalan Evren satırının yalnız etkinliği değişir. Tek istisna konumdur:
Evren'de girilir, isteği açan değil başka bir kişi onaylar (dört göz), onaylanan isteği uzlaştırıcı yazar. ServiceNow'dan
gelen konum onaylı ilk düzenlemede Evren'e devralınır. Veriler sentetiktir."""
from __future__ import annotations

import uuid

import psycopg
import pytest

from .conftest import CSRF, make_client
from .scenarios import apply_pending_reference as apply_reference

MANAGER = ("evren_reader", "evren_config_manager")
WHY = "Sentetik sınama: konum Evren'de girilir"


@pytest.fixture(scope="module")
def world():
    """ServiceNow'dan gelmiş bir grup, bir konum ve bir kişi; ADR-0090 döneminde Evren'de girilmiş bir grup."""
    tag = uuid.uuid4().hex[:6]
    ids = {k: uuid.uuid4().hex for k in ("sn_group", "sn_loc", "user", "legacy_group")}
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", (ids["sn_group"], f"SN Ekibi {tag}"))
        conn.execute("INSERT INTO ref.cmn_location (sys_id, name, city) VALUES (%s, %s, 'Ankara')",
                     (ids["sn_loc"], f"SN-LOC-{tag}"))
        conn.execute("INSERT INTO ref.sys_user (sys_id, user_name, name) VALUES (%s, %s, 'Sentetik Yönetici')",
                     (ids["user"], f"yonetici.{tag}"))
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name, source) VALUES (%s, %s, 'evren')",
                     (ids["legacy_group"], f"Eski Evren Ekibi {tag}"))
    return {**ids, "tag": tag}


def _row(client, table, name):
    body = client.get(f"/api/v1/refdata/{table}", params={"q": name}).json()
    return next((i for i in body["items"] if i["name"] == name), None)


def _proposed(client, name=None):
    items = client.get("/api/v1/refdata/requests").json()["items"]
    return [i for i in items if name is None or i["name"] == name]


def _decide(client, rid, approve=True, note=None):
    return client.post(f"/api/v1/refdata/requests/{rid}/decision", headers=CSRF, json={"approve": approve, "note": note})


def test_location_needs_a_second_person_before_the_reconciler_writes_it(world):
    tag = world["tag"]
    name = f"Evren-DC {tag}"
    with make_client(MANAGER, "konum-giren") as maker, make_client(MANAGER, "konum-onaylayan") as checker:
        r = maker.post("/api/v1/refdata/cmn_location", headers=CSRF,
                       json={"values": {"name": name, "city": "İstanbul", "parent": f"SN-LOC-{tag}"}, "reason": WHY})
        assert r.status_code == 202, r.text
        assert r.json()["status"] == "proposed" and "onaya gönderildi" in r.json()["message"]
        sid, rid = r.json()["sys_id"], r.json()["request"]
        apply_reference()
        assert _row(maker, "cmn_location", name) is None  # onaylanmadan uzlaştırıcı yazmaz

        # Aynı ad onay bekleyen istekte de sayılır
        dup = maker.post("/api/v1/refdata/cmn_location", headers=CSRF, json={"values": {"name": name.lower()}, "reason": WHY})
        assert dup.status_code == 409 and dup.json()["error"]["code"] == "ayni_ad"

        # İsteği açan karar veremez; listede kendi isteği karar verilemez görünür
        assert _decide(maker, rid).json()["error"]["code"] == "dort_goz"
        mine = _proposed(maker, name)[0]
        assert mine["own"] is True and mine["can_decide"] is False and mine["action_label"] == "Yeni kayıt"
        theirs = _proposed(checker, name)[0]
        assert theirs["can_decide"] is True and theirs["requested_by"] and theirs["status_label"] == "Onay bekliyor"
        assert {"field": "parent", "label": "Üst konum", "value": f"SN-LOC-{tag}", "before": None} in theirs["changes"]
        assert checker.get("/api/v1/refdata").json()["awaiting_my_decision"] >= 1

        # Ret gerekçe ister; onay pending yapar; ikinci karar verilemez
        assert _decide(checker, rid, approve=False, note="kısa").json()["error"]["code"] == "gerekce_gerekli"
        ok = _decide(checker, rid)
        assert ok.status_code == 200 and ok.json()["status"] == "pending"
        assert _decide(checker, rid).json()["error"]["code"] == "karar_verilmis"
        assert any(n == f"{name} eklendi" for n in apply_reference())
        row = _row(maker, "cmn_location", name)
        assert row["sys_id"] == sid and row["source"] == "evren" and row["editable"] is True and row["legacy"] is False
        assert row["city"] == "İstanbul" and row["parent_display"] == f"SN-LOC-{tag}" and row["pending"] is False
        hist = maker.get(f"/api/v1/refdata/cmn_location/{sid}/history").json()["items"][0]
        assert hist["status"] == "applied" and hist["decided_by"] and hist["decided_by"] != hist["requested_by"]

        # ServiceNow'dan gelen konum düzenlenir: onaylanınca Evren'e devralınır
        ad = maker.patch(f"/api/v1/refdata/cmn_location/{world['sn_loc']}", headers=CSRF,
                         json={"values": {"city": "İzmir"}, "reason": WHY})
        assert ad.status_code == 202 and ad.json()["adopts"] is True and "devralınır" in ad.json()["message"]
        assert _row(maker, "cmn_location", f"SN-LOC-{tag}")["request"] == "proposed"
        busy = maker.patch(f"/api/v1/refdata/cmn_location/{world['sn_loc']}", headers=CSRF,
                           json={"values": {"country": "TR"}, "reason": WHY})
        assert busy.status_code == 409 and busy.json()["error"]["code"] == "acik_istek"
        item = _proposed(checker, f"SN-LOC-{tag}")[0]
        assert item["adopts"] is True
        assert {"field": "city", "label": "Şehir", "value": "İzmir", "before": "Ankara"} in item["changes"]
        assert _decide(checker, item["id"]).status_code == 200
        assert any("devralındı" in n for n in apply_reference())
        adopted = _row(maker, "cmn_location", f"SN-LOC-{tag}")
        assert adopted["source"] == "evren" and adopted["city"] == "İzmir"

        # Ret: satır değişmez, gerekçe geçmişte
        rej = maker.patch(f"/api/v1/refdata/cmn_location/{sid}", headers=CSRF,
                          json={"values": {"city": "Bursa"}, "reason": WHY}).json()["requests"][0]
        out = _decide(checker, rej, approve=False, note="Veri merkezi İstanbul'da; değişiklik yanlış")
        assert out.json()["status"] == "declined"
        apply_reference()
        assert _row(maker, "cmn_location", name)["city"] == "İstanbul"
        last = maker.get(f"/api/v1/refdata/cmn_location/{sid}/history").json()["items"][0]
        assert last["status_label"] == "Onaylanmadı" and last["decision_note"].startswith("Veri merkezi")
        decided = checker.get("/api/v1/refdata/requests", params={"state": "decided"}).json()["items"]
        assert any(i["id"] == rej and i["status"] == "declined" for i in decided)

        # Konum pasifleşmez (ServiceNow'da da etkinlik alanı yok); bilinmeyen ve bozuk istek kimliği
        assert maker.patch(f"/api/v1/refdata/cmn_location/{sid}", headers=CSRF,
                           json={"active": False, "reason": WHY}).json()["error"]["code"] == "pasiflestirilemez"
        assert _decide(checker, uuid.uuid4().hex).status_code == 404
        assert _decide(checker, "x' OR 1=1 --").status_code == 404


def test_source_owned_master_data_is_read_only_except_legacy_activity(world):
    tag = world["tag"]
    with make_client(MANAGER, "konum-giren") as maker, make_client(MANAGER, "konum-onaylayan") as checker:
        r = maker.post("/api/v1/refdata/sys_user_group", headers=CSRF, json={"values": {"name": f"Yeni {tag}"}, "reason": WHY})
        assert r.status_code == 409 and r.json()["error"]["code"] == "ana_veri_kaynakta"
        assert "Entra ID" in r.json()["error"]["message"]
        for table in ("core_company", "cmn_department", "cmn_cost_center"):
            assert maker.post(f"/api/v1/refdata/{table}", headers=CSRF, json={"values": {"name": f"Yeni {tag}"},
                                                                             "reason": WHY}).status_code == 409
            assert maker.post(f"/api/v1/refdata/{table}/import", headers=CSRF,
                              json={"csv": "Ad\nX\n", "reason": WHY}).json()["error"]["code"] == "ana_veri_kaynakta"
        for patch in ({"values": {"email": "x@ornek.local"}}, {"active": False}):
            sn = maker.patch(f"/api/v1/refdata/sys_user_group/{world['sn_group']}", headers=CSRF, json={**patch, "reason": WHY})
            assert sn.status_code == 409 and sn.json()["error"]["code"] == "ana_veri_kaynakta"
        assert maker.get("/api/v1/refdata/sys_user").status_code == 404  # kişi kurum dizininden (F1-42)

        # ADR-0090'dan kalan Evren grubu: alan değişmez, yalnız pasifleşir (o da dört gözle)
        legacy = _row(maker, "sys_user_group", f"Eski Evren Ekibi {tag}")
        assert legacy["legacy"] is True and legacy["editable"] is False
        lid = world["legacy_group"]
        assert maker.patch(f"/api/v1/refdata/sys_user_group/{lid}", headers=CSRF,
                           json={"values": {"email": "y@ornek.local"}, "reason": WHY}).status_code == 409
        rid = maker.patch(f"/api/v1/refdata/sys_user_group/{lid}", headers=CSRF,
                          json={"active": False, "reason": WHY}).json()["requests"][0]
        apply_reference()
        assert _row(maker, "sys_user_group", f"Eski Evren Ekibi {tag}")["active"] is True  # onaysız uygulanmaz
        assert _decide(checker, rid).status_code == 200
        apply_reference()
        assert _row(maker, "sys_user_group", f"Eski Evren Ekibi {tag}")["active"] is False

        summary = maker.get("/api/v1/refdata").json()
        tables = {t["table"]: t for t in summary["tables"]}
        assert tables["cmn_location"]["evren_owned"] is True and tables["cmn_location"]["authority"] == "Evren"
        assert tables["sys_user_group"]["evren_owned"] is False and tables["sys_user_group"]["legacy"] >= 1
        assert tables["core_company"]["authority"] == "ServiceNow (ileride CRM)"
        assert [t for t, v in tables.items() if v["evren_owned"]] == ["cmn_location"]


def test_location_csv_previews_adopts_and_needs_approval(world):
    tag = world["tag"]
    csv = (f"Ad;Şehir;Üst konum\nIST-{tag};İstanbul;\nIST-{tag} / DC1;;IST-{tag}\nSN-LOC-{tag};İzmir;\n"
           f"ist-{tag};Bursa;\nBozuk-{tag};;Olmayan yer\n")
    with make_client(MANAGER, "konum-giren") as maker, make_client(MANAGER, "konum-onaylayan") as checker:
        pre = maker.post("/api/v1/refdata/cmn_location/import", headers=CSRF, json={"csv": csv, "reason": WHY})
        assert pre.status_code == 200, pre.text
        p = pre.json()
        # SN-LOC ilk testte İzmir'e devralındı: değişiklik yok
        assert p["applied"] is False and p["counts"] == {"create": 2, "unchanged": 1, "duplicate": 1, "invalid": 1}
        done = maker.post("/api/v1/refdata/cmn_location/import", headers=CSRF, json={"csv": csv, "reason": WHY, "apply": True})
        assert done.status_code == 200 and "onaya gönderildi" in done.json()["message"]
        with psycopg.connect(autocommit=True) as conn:
            batches = conn.execute("SELECT count(DISTINCT batch_id), count(*), min(status) FROM ingest.reference_edit "
                                   "WHERE reason = %s AND values->>'name' LIKE %s", (WHY, f"IST-{tag}%")).fetchone()
        assert batches == (1, 2, "proposed")
        # Onay bekleyen yeni kayıtla aynı ad ikinci yüklemede istek olmaz
        again = maker.post("/api/v1/refdata/cmn_location/import", headers=CSRF, json={"csv": f"Ad\nIST-{tag}\n", "reason": WHY})
        assert again.json()["counts"] == {"invalid": 1}
        for item in _proposed(checker):
            if item["name"].startswith(f"IST-{tag}"):
                assert _decide(checker, item["id"]).status_code == 200
        apply_reference()
        parent = _row(maker, "cmn_location", f"IST-{tag}")
        child = _row(maker, "cmn_location", f"IST-{tag} / DC1")
        assert parent["city"] == "İstanbul" and child["parent"] == parent["sys_id"] and child["parent_display"] == f"IST-{tag}"

        # ServiceNow'dan gelen konum CSV ile de devralınır
        sn_name = f"SN2-{tag}"
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("INSERT INTO ref.cmn_location (sys_id, name) VALUES (%s, %s)", (uuid.uuid4().hex, sn_name))
        plan = maker.post("/api/v1/refdata/cmn_location/import", headers=CSRF,
                          json={"csv": f"name,country\n{sn_name},TR\nIST-{tag},TR\n", "reason": WHY}).json()
        assert plan["counts"] == {"update": 2}
        assert {r["name"]: r["adopt"] for r in plan["rows"]} == {sn_name: True, f"IST-{tag}": False}
        bad = maker.post("/api/v1/refdata/cmn_location/import", headers=CSRF, json={"csv": "Şehir\nAnkara\n", "reason": WHY})
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "gecersiz_csv"


def test_reader_sees_but_cannot_write_or_decide_and_conflict_and_usage_are_flagged(world):
    tag = world["tag"]
    name = f"Çakışan Ekip {tag}"
    sid = uuid.uuid4().hex
    with psycopg.connect(autocommit=True) as conn:
        # ADR-0090 döneminden kalan Evren grubu; ServiceNow aynı adı sonradan gönderdi; bir CI Evren grubuna bağlı
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name, source) VALUES (%s, %s, 'evren')", (sid, name))
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", (uuid.uuid4().hex, name))
        ci = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, support_group) VALUES "
                          "('cmdb_ci_linux_server', %s, %s) RETURNING sys_id", (f"ref-{tag}", sid)).fetchone()[0]
    with make_client(MANAGER, "konum-giren") as maker:
        rid = maker.post("/api/v1/refdata/cmn_location", headers=CSRF,
                         json={"values": {"name": f"Okur-{tag}"}, "reason": WHY}).json()["request"]
    try:
        with make_client(("evren_reader",), "ref-okuyucu") as reader:
            summary = reader.get("/api/v1/refdata").json()
            assert summary["can_write"] is False and summary["awaiting_my_decision"] == 0
            assert next(t for t in summary["tables"] if t["table"] == "sys_user_group")["conflicts"] >= 1
            rows = reader.get("/api/v1/refdata/sys_user_group", params={"q": name, "source": "evren"}).json()
            assert [i["name"] for i in rows["items"]] == [name] and rows["can_write"] is False
            row = rows["items"][0]
            assert row["conflict"] is True and row["used_by"] == 1
            assert reader.get("/api/v1/refdata/sys_user_group", params={"q": name, "source": "servicenow"}).json()["total"] == 1
            assert reader.post("/api/v1/refdata/cmn_location", headers=CSRF,
                               json={"values": {"name": f"X {tag}"}, "reason": WHY}).status_code == 403
            assert reader.post("/api/v1/refdata/cmn_location/import", headers=CSRF,
                               json={"csv": "Ad\nX\n", "reason": WHY}).status_code == 403
            seen = [i for i in reader.get("/api/v1/refdata/requests").json()["items"] if i["id"] == rid]
            assert seen and seen[0]["can_decide"] is False
            assert _decide(reader, rid).status_code == 403
            assert reader.post(f"/api/v1/refdata/requests/{rid}/decision", json={"approve": True}).json()["error"]["code"] == "csrf"
            assert reader.get("/api/v1/me").json()["can"]["reference"] is False
        with make_client(MANAGER, "konum-giren") as mgr:
            assert mgr.get("/api/v1/me").json()["can"]["reference"] is True
    finally:
        with psycopg.connect(autocommit=True) as conn:  # emekli: sonraki sayımlara girmez (CI silinmez)
            conn.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (ci,))


def test_duplicates_are_grouped_by_name_key_and_mapped_to_a_canonical_with_four_eyes():
    """ADR-0099: "Ağ Ekibi" ile "AG EKIBI" aynı ad anahtarını taşır; Evren önerir, bir kişi eşler, başkası onaylar.
    Kaynak satırı değişmez; CI'lar kanonik kayda çözülür (uzlaştırıcı testinde). CSV kaynak sahibine bildirim içindir."""
    tag = uuid.uuid4().hex[:6]
    canon, dup, dup2 = (uuid.uuid4().hex for _ in range(3))
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s), (%s, %s), (%s, %s)",
                     (canon, f"Ağ Ekibi {tag}", dup, f"AG EKIBI {tag}", dup2, f"ag-ekibi {tag}"))
        ci = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, support_group) VALUES "
                          "('cmdb_ci_linux_server', %s, %s) RETURNING sys_id", (f"dup-{tag}", canon)).fetchone()[0]
    try:
        with make_client(MANAGER, "konum-giren") as maker, make_client(MANAGER, "konum-onaylayan") as checker:
            body = maker.get("/api/v1/refdata/sys_user_group/duplicates").json()
            group = next(g for g in body["groups"] if g["key"] == f"ag ekibi {tag}")
            assert {r["sys_id"] for r in group["rows"]} == {canon, dup, dup2}
            assert group["suggested"] == canon and group["rows"][0]["used_by"] == 1   # en çok kullanılan önerilir
            summary = {t["table"]: t for t in maker.get("/api/v1/refdata").json()["tables"]}
            assert summary["sys_user_group"]["duplicates"] >= 1
            csv = maker.get("/api/v1/refdata/sys_user_group/duplicates", params={"format": "csv"})
            assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
            assert "Anahtar;Ad;Kaynak;sys_id;Kullanan CI;Önerilen kanonik" in csv.text and f"AG EKIBI {tag}" in csv.text

            # Doğrulamalar: kendine, bilinmeyen kayda, bozuk kimlikle eşleme yok
            bad = maker.post(f"/api/v1/refdata/sys_user_group/{dup}/alias", headers=CSRF,
                             json={"canonical": dup, "reason": WHY})
            assert bad.json()["error"]["code"] == "kendine_esleme"
            assert maker.post(f"/api/v1/refdata/sys_user_group/{dup}/alias", headers=CSRF,
                              json={"canonical": uuid.uuid4().hex, "reason": WHY}).status_code == 404
            assert maker.post(f"/api/v1/refdata/sys_user_group/{dup}/alias", headers=CSRF,
                              json={"canonical": "x' OR 1=1", "reason": WHY}).status_code == 422
            assert maker.post(f"/api/v1/refdata/sys_user_group/{dup}/unalias", headers=CSRF,
                              json={"reason": WHY}).json()["error"]["code"] == "esli_degil"

            r = maker.post(f"/api/v1/refdata/sys_user_group/{dup}/alias", headers=CSRF, json={"canonical": canon, "reason": WHY})
            assert r.status_code == 202 and "onaya gönderildi" in r.json()["message"]
            item = next(i for i in checker.get("/api/v1/refdata/requests").json()["items"] if i["id"] == r.json()["request"])
            assert item["action_label"] == "Kanonik kayda eşleme" and item["changes"] == [
                {"field": "canonical", "label": "Kanonik kayıt", "value": f"Ağ Ekibi {tag}", "before": None}]
            assert _decide(maker, item["id"]).json()["error"]["code"] == "dort_goz"
            assert _decide(checker, item["id"]).status_code == 200
            assert any("kanonik kaydına eşlendi" in n for n in apply_reference())
            row = _row(maker, "sys_user_group", f"AG EKIBI {tag}")
            assert row["alias"] is True and row["canonical"] == canon and row["canonical_display"] == f"Ağ Ekibi {tag}"
            assert row["source"] == "servicenow"                     # kaynak satırı değişmedi
            # Zincir yok: takma ada eşlenmez; kanonik kayıt başka yere eşlenmez
            z1 = maker.post(f"/api/v1/refdata/sys_user_group/{dup2}/alias", headers=CSRF,
                            json={"canonical": dup, "reason": WHY})
            assert z1.json()["error"]["code"] == "kanonik_takma_ad"
            z2 = maker.post(f"/api/v1/refdata/sys_user_group/{canon}/alias", headers=CSRF,
                            json={"canonical": dup2, "reason": WHY})
            assert z2.json()["error"]["code"] == "takma_adlari_var"
            again = maker.post(f"/api/v1/refdata/sys_user_group/{dup}/alias", headers=CSRF,
                               json={"canonical": dup2, "reason": WHY})
            assert again.json()["error"]["code"] == "zaten_esli"
            # Takma ad gruptan çıkar; eşleme kaldırılınca geri gelir
            group = next(g for g in maker.get("/api/v1/refdata/sys_user_group/duplicates").json()["groups"]
                         if g["key"] == f"ag ekibi {tag}")
            assert {r["sys_id"] for r in group["rows"]} == {canon, dup2}
            assert next(r for r in group["rows"] if r["sys_id"] == canon)["aliases"] == 1
            un = maker.post(f"/api/v1/refdata/sys_user_group/{dup}/unalias", headers=CSRF, json={"reason": WHY})
            assert un.status_code == 202
            assert _decide(checker, un.json()["request"]).status_code == 200
            apply_reference()
            assert _row(maker, "sys_user_group", f"AG EKIBI {tag}")["alias"] is False
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (ci,))


def test_name_check_uses_the_master_key():
    """Yazım farkı aynı kayıttır: "İstanbul DC" varken "istanbul-dc" konumu açılmaz; şirkette tür eki de fark değildir."""
    tag = uuid.uuid4().hex[:6]
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.cmn_location (sys_id, name) VALUES (%s, %s)", (uuid.uuid4().hex, f"İstanbul DC {tag}"))
    with make_client(MANAGER, "konum-giren") as maker:
        r = maker.post("/api/v1/refdata/cmn_location", headers=CSRF,
                       json={"values": {"name": f"ISTANBUL-dc {tag}"}, "reason": WHY})
        assert r.status_code == 409 and r.json()["error"]["code"] == "ayni_ad"
        assert f"İstanbul DC {tag}" in r.json()["error"]["message"]
        pre = maker.post("/api/v1/refdata/cmn_location/import", headers=CSRF,
                         json={"csv": f"Ad;Ülke\nistanbul / dc {tag};TR\n", "reason": WHY}).json()
        assert pre["counts"] == {"update": 1} and pre["rows"][0]["adopt"] is True   # aynı kayıt: devralma güncellemesi


def test_company_shows_customer_and_parent_and_group_shows_members():
    """M1.3 (ADR-0100): şirkette müşteri bayrağı ve üst şirket (salt okunur, kaynağından); grupta üyeler, üyeliğin
    kaynağıyla (ServiceNow üyeliği rol vermez). Table API aynı alanları ServiceNow adlarıyla döner."""
    tag = uuid.uuid4().hex[:6]
    holding, sub, grp, u1, u2 = (uuid.uuid4().hex for _ in range(5))
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true), (%s, %s, true)",
                     (holding, f"Müşteri Holding {tag}", sub, f"Müşteri Bilişim {tag}"))
        conn.execute("UPDATE ref.core_company SET parent = %s WHERE sys_id = %s", (holding, sub))
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", (grp, f"Üyelik Ekibi {tag}"))
        conn.execute("INSERT INTO ref.sys_user (sys_id, user_name, name) VALUES (%s, %s, 'Ayşe Üye'), (%s, %s, 'Can Üye')",
                     (u1, f"ayse.{tag}", u2, f"can.{tag}"))
        conn.execute('INSERT INTO ref.sys_user_grmember (sys_id, "group", "user", source) VALUES (%s, %s, %s, %s), '
                     "(%s, %s, %s, %s)", (uuid.uuid4().hex, grp, u1, "servicenow", uuid.uuid4().hex, grp, u2, "evren"))
    with make_client(("evren_reader",), "ref-okuyucu") as reader:
        row = _row(reader, "core_company", f"Müşteri Bilişim {tag}")
        assert row["customer"] is True and row["parent"] == holding and row["parent_display"] == f"Müşteri Holding {tag}"
        fields = {f["name"] for t in reader.get("/api/v1/refdata").json()["tables"] if t["table"] == "core_company"
                  for f in t["fields"]}
        assert {"customer", "parent"} <= fields
        sn = reader.get("/api/now/table/core_company", params={"sysparm_query": f"sys_id={sub}",
                                                              "sysparm_fields": "name,customer,parent"}).json()
        (got,) = sn["result"]
        assert got["name"] == f"Müşteri Bilişim {tag}" and got["customer"] == "true"
        assert got["parent"]["value"] == holding and got["parent"]["link"].endswith(f"/api/now/table/core_company/{holding}")
        body = reader.get(f"/api/v1/refdata/sys_user_group/{grp}/members").json()
        assert [(m["name"], m["source_label"], m["grants_roles"]) for m in body["items"]] == [
            ("Ayşe Üye", "ServiceNow", False), ("Can Üye", "Evren", True)]
        assert "email" not in body["items"][0]                                # kişisel veri en az
        assert reader.get(f"/api/v1/refdata/core_company/{holding}/members").status_code == 404
        assert reader.get("/api/v1/refdata/sys_user_group/x'--/members").status_code == 404


def test_directory_group_is_suggested_as_canonical_over_servicenow_duplicate():
    """ADR-0101: grubun yetkili kaynağı kurum dizinidir. Dizinden gelen "Ağ Ekibi" ile ServiceNow'daki aynı adlı grup
    olası mükerrerdir; CI'lar ServiceNow grubunu kullansa da kanonik önerisi dizin satırıdır (insan eşler)."""
    tag = uuid.uuid4().hex[:6]
    sn, entra = uuid.uuid4().hex, uuid.uuid4().hex
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name, source) VALUES (%s, %s, 'servicenow'), "
                     "(%s, %s, 'entra')", (sn, f"Ağ Ekibi {tag}", entra, f"AG-EKIBI {tag}"))
        ci = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, support_group) VALUES "
                          "('cmdb_ci_linux_server', %s, %s) RETURNING sys_id", (f"dir-{tag}", sn)).fetchone()[0]
    try:
        with make_client(MANAGER, "konum-giren") as maker:
            body = maker.get("/api/v1/refdata/sys_user_group/duplicates").json()
            group = next(g for g in body["groups"] if g["key"] == f"ag ekibi {tag}")
            assert group["suggested"] == entra and group["rows"][0]["source_label"] == "Entra ID"
            assert next(r for r in group["rows"] if r["sys_id"] == sn)["used_by"] == 1
            summary = {t["table"]: t for t in maker.get("/api/v1/refdata").json()["tables"]}
            assert summary["sys_user_group"]["authority"].startswith("Kurum dizini")
    finally:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (ci,))
            conn.execute("UPDATE ref.sys_user_group SET active = false WHERE sys_id = ANY(%s)", ([sn, entra],))
