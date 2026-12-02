"""Referans verilerinin panelden yönetimi (C1.8b, F1-41, ADR-0090): destek grubu, konum, departman, maliyet merkezi,
şirket. Elle giriş ve CSV istek olur, uzlaştırıcı yazar; ServiceNow satırı değişmez; aynı adla ikinci kayıt açılmaz.
Veriler sentetiktir."""
from __future__ import annotations

import uuid

import psycopg
import pytest

from .conftest import CSRF, make_client
from .scenarios import apply_pending_reference as apply_reference

MANAGER = ("evren_reader", "evren_config_manager")
WHY = "Sentetik sınama: ServiceNow'da henüz yok"


@pytest.fixture(scope="module")
def world():
    """ServiceNow'dan gelmiş bir grup, bir konum ve bir kişi (yönetici olarak adla girilecek)."""
    tag = uuid.uuid4().hex[:6]
    ids = {k: uuid.uuid4().hex for k in ("sn_group", "sn_loc", "user")}
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", (ids["sn_group"], f"SN Ekibi {tag}"))
        conn.execute("INSERT INTO ref.cmn_location (sys_id, name) VALUES (%s, %s)", (ids["sn_loc"], f"SN-LOC-{tag}"))
        conn.execute("INSERT INTO ref.sys_user (sys_id, user_name, name) VALUES (%s, %s, 'Sentetik Yönetici')",
                     (ids["user"], f"yonetici.{tag}"))
    return {**ids, "tag": tag}


def _row(client, table, name):
    body = client.get(f"/api/v1/refdata/{table}", params={"q": name}).json()
    return next((i for i in body["items"] if i["name"] == name), None)


def test_create_apply_list_history_and_conflict_rules(world):
    tag = world["tag"]
    name = f"Evren Ekibi {tag}"
    with make_client(MANAGER, "ref-yonetici") as mgr:
        r = mgr.post("/api/v1/refdata/sys_user_group", headers=CSRF,
                     json={"values": {"name": name, "email": "Ekip@Ornek.Local", "manager": f"yonetici.{tag}"},
                           "reason": WHY})
        assert r.status_code == 202, r.text
        sid = r.json()["sys_id"]
        assert _row(mgr, "sys_user_group", name) is None  # uzlaştırıcı yazmadan satır yok
        assert any(n == f"{name} eklendi" for n in apply_reference())
        row = _row(mgr, "sys_user_group", name)
        assert row["sys_id"] == sid and row["source"] == "evren" and row["source_label"] == "Evren"
        assert row["editable"] is True and row["email"] == "ekip@ornek.local" and row["manager_display"] == f"yonetici.{tag}"
        assert row["active"] is True and row["conflict"] is False and row["pending"] is False
        hist = mgr.get(f"/api/v1/refdata/sys_user_group/{sid}/history").json()["items"]
        assert hist[0]["action"] == "create" and hist[0]["status"] == "applied" and hist[0]["reason"] == WHY
        assert hist[0]["requested_by"] and {"label": "Yönetici", "field": "manager", "value": f"yonetici.{tag}"} in \
            hist[0]["changes"]

        # Aynı ad (büyük/küçük harf farkı) ve ServiceNow'daki ad: yeni kayıt açılmaz
        dup = mgr.post("/api/v1/refdata/sys_user_group", headers=CSRF, json={"values": {"name": name.upper()}, "reason": WHY})
        assert dup.status_code == 409 and dup.json()["error"]["code"] == "ayni_ad"
        sn = mgr.post("/api/v1/refdata/sys_user_group", headers=CSRF, json={"values": {"name": f"sn ekibi {tag}"},
                                                                          "reason": WHY})
        assert sn.status_code == 409 and "ServiceNow" in sn.json()["error"]["message"]
        # ServiceNow satırı Evren'de değişmez
        r = mgr.patch(f"/api/v1/refdata/sys_user_group/{world['sn_group']}", headers=CSRF,
                      json={"values": {"email": "x@ornek.local"}, "reason": WHY})
        assert r.status_code == 409 and r.json()["error"]["code"] == "servicenow_kaydi"
        # Doğrulama: tanımsız alan, bulunamayan yönetici, kısa gerekçe, boş istek, bilinmeyen tablo
        bad = mgr.post("/api/v1/refdata/sys_user_group", headers=CSRF,
                       json={"values": {"name": f"Yeni {tag}", "renk": "mavi", "manager": "yok.kimse"}, "reason": WHY})
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "gecersiz_alan"
        hatalar = " ".join(d["hata"] for d in bad.json()["error"]["details"])
        assert "Tanımsız alan: renk" in hatalar and "\"yok.kimse\" bulunamadı" in hatalar
        assert mgr.patch(f"/api/v1/refdata/sys_user_group/{sid}", headers=CSRF,
                         json={"values": {"email": ""}, "reason": "kısa"}).status_code == 422
        assert mgr.patch(f"/api/v1/refdata/sys_user_group/{sid}", headers=CSRF,
                         json={"values": {}, "reason": WHY}).json()["error"]["code"] == "bos_istek"
        assert mgr.get("/api/v1/refdata/sys_user").status_code == 404  # kişi kurum dizininden (F1-42)
        assert mgr.patch(f"/api/v1/refdata/cmn_location/{world['sn_loc']}", headers=CSRF,
                         json={"active": False, "reason": WHY}).status_code == 409

        # Değişiklik: e-posta temizlenir; ardından pasifleşir (silinmez) ve geçmişte kalır
        assert mgr.patch(f"/api/v1/refdata/sys_user_group/{sid}", headers=CSRF,
                         json={"values": {"email": ""}, "active": False, "reason": WHY}).status_code == 202
        assert _row(mgr, "sys_user_group", name)["pending"] is True
        apply_reference()
        row = _row(mgr, "sys_user_group", name)
        assert row["email"] is None and row["active"] is False and row["pending"] is False
        actions = [h["action"] for h in mgr.get(f"/api/v1/refdata/sys_user_group/{sid}/history").json()["items"]]
        assert actions == ["deactivate", "update", "create"]
        summary = mgr.get("/api/v1/refdata").json()
        grp = next(t for t in summary["tables"] if t["table"] == "sys_user_group")
        assert summary["can_write"] is True and grp["inactive"] >= 1 and grp["can_deactivate"] is True
        assert next(t for t in summary["tables"] if t["table"] == "cmn_location")["can_deactivate"] is False


def test_csv_import_previews_then_applies_one_batch_with_parent_in_same_file(world):
    tag = world["tag"]
    csv = (f"Ad;Şehir;Üst konum\nIST-{tag};İstanbul;\nIST-{tag} / DC1;;IST-{tag}\nSN-LOC-{tag};İzmir;\n"
           f"ist-{tag};Bursa;\nBozuk-{tag};;Olmayan yer\n")
    with make_client(MANAGER, "ref-yonetici") as mgr:
        pre = mgr.post("/api/v1/refdata/cmn_location/import", headers=CSRF, json={"csv": csv, "reason": WHY})
        assert pre.status_code == 200, pre.text
        p = pre.json()
        assert p["applied"] is False and p["counts"] == {"create": 2, "servicenow": 1, "duplicate": 1, "invalid": 1}
        assert _row(mgr, "cmn_location", f"IST-{tag}") is None
        done = mgr.post("/api/v1/refdata/cmn_location/import", headers=CSRF, json={"csv": csv, "reason": WHY, "apply": True})
        assert done.status_code == 200 and done.json()["applied"] is True
        with psycopg.connect(autocommit=True) as conn:
            batches = conn.execute("SELECT count(DISTINCT batch_id), count(*) FROM ingest.reference_edit "
                                   "WHERE reason = %s AND values->>'name' LIKE %s", (WHY, f"IST-{tag}%")).fetchone()
        assert batches == (1, 2)
        apply_reference()
        parent = _row(mgr, "cmn_location", f"IST-{tag}")
        child = _row(mgr, "cmn_location", f"IST-{tag} / DC1")
        assert parent["city"] == "İstanbul" and child["parent"] == parent["sys_id"] and child["parent_display"] == f"IST-{tag}"
        assert _row(mgr, "cmn_location", f"SN-LOC-{tag}")["city"] is None  # ServiceNow satırına dokunulmadı
        # İkinci yükleme: Evren satırı güncellenir, değişmeyen atlanır
        again = mgr.post("/api/v1/refdata/cmn_location/import", headers=CSRF,
                         json={"csv": f"name,country\nIST-{tag},TR\nIST-{tag} / DC1,\n", "reason": WHY}).json()
        assert again["counts"] == {"update": 1, "unchanged": 1}
        bad = mgr.post("/api/v1/refdata/cmn_location/import", headers=CSRF, json={"csv": "Şehir\nAnkara\n", "reason": WHY})
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "gecersiz_csv"


def test_reader_sees_but_cannot_write_and_conflict_and_usage_are_flagged(world):
    tag = world["tag"]
    name = f"Çakışan Ekip {tag}"
    with make_client(MANAGER, "ref-yonetici") as mgr:
        sid = mgr.post("/api/v1/refdata/sys_user_group", headers=CSRF, json={"values": {"name": name}, "reason": WHY}).json()["sys_id"]
    apply_reference()
    with psycopg.connect(autocommit=True) as conn:
        # ServiceNow aynı adı sonradan gönderdi; bir CI Evren grubuna bağlı
        conn.execute("INSERT INTO ref.sys_user_group (sys_id, name) VALUES (%s, %s)", (uuid.uuid4().hex, name))
        ci = conn.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, support_group) VALUES "
                          "('cmdb_ci_linux_server', %s, %s) RETURNING sys_id", (f"ref-{tag}", sid)).fetchone()[0]
    try:
        with make_client(("evren_reader",), "ref-okuyucu") as reader:
            summary = reader.get("/api/v1/refdata").json()
            assert summary["can_write"] is False
            assert next(t for t in summary["tables"] if t["table"] == "sys_user_group")["conflicts"] >= 1
            rows = reader.get("/api/v1/refdata/sys_user_group", params={"q": name, "source": "evren"}).json()
            assert [i["name"] for i in rows["items"]] == [name] and rows["can_write"] is False
            row = rows["items"][0]
            assert row["conflict"] is True and row["used_by"] == 1
            assert reader.get("/api/v1/refdata/sys_user_group", params={"q": name, "source": "servicenow"}).json()["total"] == 1
            assert reader.post("/api/v1/refdata/sys_user_group", headers=CSRF,
                               json={"values": {"name": f"X {tag}"}, "reason": WHY}).status_code == 403
            assert reader.post("/api/v1/refdata/cmn_location/import", headers=CSRF,
                               json={"csv": "Ad\nX\n", "reason": WHY}).status_code == 403
            assert reader.post("/api/v1/refdata/sys_user_group", json={"values": {"name": "X"}, "reason": WHY}
                               ).json()["error"]["code"] == "csrf"
            assert reader.get("/api/v1/me").json()["can"]["reference"] is False
        with make_client(MANAGER, "ref-yonetici") as mgr:
            assert mgr.get("/api/v1/me").json()["can"]["reference"] is True
    finally:
        with psycopg.connect(autocommit=True) as conn:  # emekli: sonraki sayımlara girmez (CI silinmez)
            conn.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (ci,))
