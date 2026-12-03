"""Mükerrer CI giderme uçları (D1.2b, F1-43, ADR-0094): olası mükerrerler, önizleme, birleştirme ve geri alma isteği.

Yetki (Eşleştirme analisti, iki sınıfta), CSRF, idempotency, engeller (seri çelişkisi, bekleyen istek, birleştirme yasağı),
uzlaştırıcıyla uçtan uca uygulama ve geri alma. Veriler sentetiktir.
"""
from __future__ import annotations

import uuid

import psycopg

from .conftest import CSRF
from .scenarios import apply_pending_merges, make_duplicate_pair, make_review_item


def _key() -> str:
    return f"t-{uuid.uuid4()}"


def _body(dup: str, note: str = "Aynı sunucu iki kez kayıtlı (vCenter eski ad)") -> dict[str, str]:
    return {"duplicate_ci": dup, "note": note, "idempotency_key": _key()}


def test_detail_lists_candidates_and_preview_recommends_main(client, reader):
    main, dup, tag = make_duplicate_pair()
    doc = client.get(f"/api/v1/ci/{main}").json()["dedup"]
    assert doc["duplicate_of"] is None and doc["can_merge"] is True and doc["history"] == []
    [cand] = [c for c in doc["candidates"] if c["sys_id"] == dup]
    assert cand["name"] == f"dp-{tag}-eski" and cand["reasons"] == ["Aynı dış kimlik"]
    assert reader.get(f"/api/v1/ci/{main}").json()["dedup"]["can_merge"] is False

    pv = client.get(f"/api/v1/ci/{dup}/merge-preview", params={"other": main}).json()
    assert (pv["main"], pv["duplicate"]) == (main, dup)  # en eski oluşturulan önerilir
    assert pv["recommended"] == {"sys_id": main, "criterion": "oldest", "reason": "En eski oluşturulan CI"}
    assert pv["blockers"] == [] and pv["allowed"] is True and pv["moves"]["records"] == 0
    assert pv["moves"]["links"] == [{"data_source": "vCenter", "source_key": f"dp-v-{tag}", "method": "rule"}]
    assert {s["sys_id"]: s["sources"] for s in pv["sides"]} == {main: ["BMC"], dup: ["vCenter"]}
    # İnsan öneriyi değiştirebilir; salt okuyucu önizler ama birleştiremez
    swapped = client.get(f"/api/v1/ci/{dup}/merge-preview", params={"other": main, "main": dup}).json()
    assert (swapped["main"], swapped["duplicate"]) == (dup, main) and swapped["moves"]["links"][0]["data_source"] == "BMC"
    ro = reader.get(f"/api/v1/ci/{dup}/merge-preview", params={"other": main}).json()
    assert ro["can_merge"] is False and ro["allowed"] is False

    bad = client.get(f"/api/v1/ci/{dup}/merge-preview", params={"other": main, "main": "f" * 32})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "ana_ci_gecersiz"
    assert client.get(f"/api/v1/ci/{dup}/merge-preview", params={"other": dup}).status_code == 422
    assert client.get(f"/api/v1/ci/{dup}/merge-preview", params={"other": "0" * 32}).status_code == 404
    assert client.get(f"/api/v1/ci/{dup}/merge-preview", params={"other": "X"}).status_code == 422


def test_merge_end_to_end_and_undo(client, reader):
    main, dup, tag = make_duplicate_pair()
    with psycopg.connect(autocommit=True) as conn:  # mükerrere bağlı açık olay (sahibi rolle)
        (inc,) = conn.execute("""INSERT INTO itsm.task (sys_class_name, number, short_description, state, cmdb_ci,
                                                        opened_by, sys_created_by, sys_updated_by)
                                  VALUES ('incident', %s, 'Disk doluyor', 2, %s, 'ayse', 'ayse', 'ayse')
                                  RETURNING sys_id""", (f"INC{int(tag, 16) % 10**8:08d}", dup)).fetchone()
    pv = client.get(f"/api/v1/ci/{main}/merge-preview", params={"other": dup}).json()
    assert pv["moves"]["records"] == 1
    url = f"/api/v1/ci/{main}/merge"
    body = _body(dup)
    assert client.post(url, json=body).status_code == 403  # CSRF başlığı yok
    short = client.post(url, json={**body, "note": "  kısa  "}, headers=CSRF)
    assert short.status_code == 422 and short.json()["error"]["code"] == "gerekce_kisa"
    assert reader.post(url, json=body, headers=CSRF).status_code == 403
    r = client.post(url, json=body, headers=CSRF)
    assert r.status_code == 202, r.text
    req = r.json()
    assert req["status"] == "pending" and (req["main_ci"], req["duplicate_ci"]) == (main, dup)
    again = client.post(url, json=body, headers=CSRF)
    assert again.status_code == 202 and again.json()["replayed"] is True and again.json()["id"] == req["id"]
    conflict = client.post(url, json={**body, "note": "Başka bir gerekçe yazıldı"}, headers=CSRF)
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "idempotency_cakismasi"
    twice = client.post(url, json=_body(dup), headers=CSRF)
    assert twice.status_code == 409 and twice.json()["error"]["code"] == "bekleyen_istek"
    pending = client.get(f"/api/v1/ci/{dup}").json()["dedup"]
    assert pending["pending"] is True and pending["history"][0]["side"] == "duplicate"
    with psycopg.connect() as conn:
        (n,) = conn.execute("""SELECT count(*) FROM audit.security_event WHERE action = 'ci_merge'
                                AND resource = %s""", (f"cmdb_ci:{dup}",)).fetchone()
        (ev,) = conn.execute("""SELECT count(*) FROM events.outbox WHERE event_type = 'evren.ci.merge.requested.v1'
                                 AND aggregate_id = %s""", (dup,)).fetchone()
    assert (n, ev) == (1, 1)

    assert apply_pending_merges() == ["merge"]
    merged = client.get(f"/api/v1/ci/{dup}").json()
    assert merged["dedup"]["duplicate_of"] == {"sys_id": main, "name": f"dp-{tag}", "hidden": False}
    assert merged["dedup"]["candidates"] == [] and merged["sources"] == ["Manual"]  # emeklilik elle kaydında
    [item] = merged["dedup"]["history"]
    assert item["status"] == "applied" and item["can_undo"] is True and "emekliye" in item["result_note"]
    host = client.get(f"/api/v1/ci/{main}").json()
    assert host["sources"] == ["BMC", "vCenter"] and any(a["attribute"] == "ram" for a in host["attributes"])
    assert next(lk for lk in host["links"] if lk["data_source"] == "vCenter")["method"] == "merge"
    assert reader.get(f"/api/v1/ci/{dup}").json()["dedup"]["history"][0]["can_undo"] is False
    with psycopg.connect() as conn:
        assert conn.execute("SELECT cmdb_ci FROM itsm.task WHERE sys_id = %s", (inc,)).fetchone()[0] == main
    assert "1 açık süreç kaydı ana CI'a bağlandı" in item["result_note"]
    blocked = client.post(url, json=_body(dup), headers=CSRF)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "zaten_birlestirildi"

    undo_url = f"/api/v1/merges/{req['id']}/undo"
    undo = {"note": "Yanlış birleştirildi, ayrı sunucular", "idempotency_key": _key()}
    assert client.post(undo_url, json=undo).status_code == 403  # CSRF
    assert reader.post(undo_url, json=undo, headers=CSRF).status_code == 403
    u = client.post(undo_url, json=undo, headers=CSRF)
    assert u.status_code == 202 and u.json()["action"] == "unmerge", u.text
    dup_again = client.post(undo_url, json={**undo, "idempotency_key": _key()}, headers=CSRF)
    assert dup_again.status_code == 409 and dup_again.json()["error"]["code"] == "bekleyen_istek"
    assert apply_pending_merges() == ["unmerge"]
    back = client.get(f"/api/v1/ci/{dup}").json()
    assert back["dedup"]["duplicate_of"] is None and back["sources"] == ["Manual", "vCenter"]
    first, *_ = back["dedup"]["history"]
    assert first["action"] == "unmerge" and first["status"] == "applied"
    orig = next(h for h in back["dedup"]["history"] if h["id"] == req["id"])
    assert orig["undone"] is True and orig["can_undo"] is False
    assert client.get(f"/api/v1/ci/{main}").json()["sources"] == ["BMC"]
    with psycopg.connect() as conn:
        assert conn.execute("SELECT cmdb_ci FROM itsm.task WHERE sys_id = %s", (inc,)).fetchone()[0] == dup
    late = client.post(undo_url, json={**undo, "idempotency_key": _key()}, headers=CSRF)
    assert late.status_code == 409 and late.json()["error"]["code"] == "birlestirme_degisti"
    assert client.post(undo_url, json=undo, headers=CSRF).json()["replayed"] is True


def test_merge_blockers(client):
    item, a, _ = make_review_item()  # iki ServiceNow CI'ı aynı adla, farklı seriyle; kuyrukta birlikte aday
    with psycopg.connect() as conn:
        (cands,) = conn.execute("SELECT candidates FROM ingest.match_candidate WHERE sys_id = %s", (item,)).fetchone()
    b = next(c["sys_id"] for c in cands if c["sys_id"] != a)
    doc = client.get(f"/api/v1/ci/{a}").json()["dedup"]
    assert any(c["sys_id"] == b and "Eşleştirme kuyruğunda aynı kaydın iki adayı" in c["reasons"]
               for c in doc["candidates"])
    pv = client.get(f"/api/v1/ci/{a}/merge-preview", params={"other": b}).json()
    assert [x["code"] for x in pv["blockers"]] == ["serial_celiski"] and pv["allowed"] is False
    assert any("ServiceNow'da da kayıtlı" in w for w in pv["warnings"])
    r = client.post(f"/api/v1/ci/{a}/merge", json=_body(b), headers=CSRF)
    assert r.status_code == 409 and r.json()["error"]["code"] == "serial_celiski"
    assert "Ayır" in r.json()["error"]["message"]

    main, dup, _ = make_duplicate_pair()
    same = client.post(f"/api/v1/ci/{main}/merge", json=_body(main), headers=CSRF)
    assert same.status_code == 422 and same.json()["error"]["code"] == "ayni_ci"
    missing = client.post(f"/api/v1/ci/{main}/merge", json=_body("0" * 32), headers=CSRF)
    assert missing.status_code == 422 and missing.json()["error"]["code"] == "mukerrer_yok"
    assert client.post(f"/api/v1/ci/{'0' * 32}/merge", json=_body(dup), headers=CSRF).status_code == 404
    extra = client.post(f"/api/v1/ci/{main}/merge", json={**_body(dup), "main_ci": main}, headers=CSRF)
    assert extra.status_code == 422  # bilinmeyen alan
    # Birleştirme yasağı istisnası: mükerrerin kaynak kaydı bu ana CI'a bağlanamaz
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO ingest.rule_exception (kind, data_source, source_key, ci_sys_id, reason, status,
                                                           requested_by, decided_by, decided_at, valid_until)
                        SELECT 'no_merge', data_source, source_key, %s, 'Ayrı sunucular; sanal kopya', 'active',
                               'hazirlayan', 'onaylayan', now(), now() + interval '30 days'
                          FROM ingest.identity_link WHERE ci_sys_id = %s AND active AND data_source = 'vCenter'""",
                     (main, dup))
    no = client.post(f"/api/v1/ci/{main}/merge", json=_body(dup), headers=CSRF)
    assert no.status_code == 409 and no.json()["error"]["code"] == "birlestirme_yasagi"
    assert client.post(f"/api/v1/merges/{'0' * 32}/undo", json={"note": "Geri alınsın lütfen",
                                                                 "idempotency_key": _key()},
                       headers=CSRF).status_code == 404


def test_two_customers_cis_are_never_merged(client):
    """T1.3 (ADR-0102): iki müşterinin CI'ı birleştirilemez (önizlemede engel, istekte 409); sağlayıcının CI'ı
    müşterininkiyle birleştirilebilir."""
    main, dup, _ = make_duplicate_pair()
    a, b = uuid.uuid4().hex, uuid.uuid4().hex
    tag = a[:6]
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true), (%s, %s, true)",
                     (a, f"Anadolu {tag}", b, f"Bora {tag}"))
        conn.execute("UPDATE cmdb.cmdb_ci SET company = %s WHERE sys_id = %s", (a, main))
    open_ = client.get(f"/api/v1/ci/{main}/merge-preview", params={"other": dup, "main": main}).json()
    assert "musteri_farkli" not in [x["code"] for x in open_["blockers"]]  # sağlayıcının CI'ı birleşebilir
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("UPDATE cmdb.cmdb_ci SET company = %s WHERE sys_id = %s", (b, dup))
    pv = client.get(f"/api/v1/ci/{main}/merge-preview", params={"other": dup, "main": main}).json()
    assert "musteri_farkli" in [x["code"] for x in pv["blockers"]] and pv["allowed"] is False
    assert f"Anadolu {tag} / Bora {tag}" in next(x["message"] for x in pv["blockers"] if x["code"] == "musteri_farkli")
    r = client.post(f"/api/v1/ci/{main}/merge", json=_body(dup), headers=CSRF)
    assert r.status_code == 409 and r.json()["error"]["code"] == "musteri_farkli"
