"""GRC Platformu aktarımı API'si (A1.5, ADR-0061): bağ kurma, değiştirme, şimdi gönder, gönderim geçmişi, kanıt indirme
ve özet doğrulaması. Olumsuz senaryolar: yetkisiz yönetim (okuyucu), geçersiz kontrol, GRC'de otomatik olmayan kontrol,
aynı GRC kontrolüne ikinci kaynak, kısa gerekçe, duraklatılmış bağda gönderim, emekli bağın değişmesi, kurcalanmış
kanıt (409 + güvenlik olayı). Veriler sentetiktir; gönderimi görev çalışanı yapar (services/governance testleri)."""
from __future__ import annotations

import hashlib
import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb

from evren_core.grc import canonical, content_sha256

from .conftest import CSRF, make_client


def owner():
    return psycopg.connect(autocommit=True)


@pytest.fixture(scope="module", autouse=True)
def grc_world():
    with owner() as o:
        o.execute("UPDATE gov.grc_link SET state = 'retired' WHERE state <> 'retired'")
        for i, code, name in ((101, "KTL-0101", "CMDB kapsam denetimi"), (103, "KTL-0103", "Üretim CI sahipliği"),
                              (106, "KTL-0106", "CMDB veri kalitesi")):
            o.execute("""INSERT INTO gov.grc_control (id, code, name, frequency, criticality, present)
                         VALUES (%s, %s, %s, 'monthly', 'high', true)
                         ON CONFLICT (id) DO UPDATE SET present = true""", (i, code, name))
        o.execute("""INSERT INTO gov.grc_control (id, code, name, present) VALUES (150, 'KTL-0150', 'Pasif', false)
                     ON CONFLICT (id) DO UPDATE SET present = false""")
    yield


@pytest.fixture(scope="module")
def operator():
    with make_client(("evren_operator",), "grc-operator") as c:
        yield c


@pytest.fixture(scope="module")
def auditor():
    with make_client(("evren_auditor",), "grc-denetci") as c:
        yield c


@pytest.fixture(scope="module")
def reader():
    with make_client(("evren_reader",), "grc-okuyucu") as c:
        yield c


def _link(c, control="CMDB-03", grc_id=103, **kw):
    return c.post("/api/v1/grc/links", json={"control": control, "grc_control_id": grc_id,
                                              "reason": "Denetim planı gereği bağlandı", **kw}, headers=CSRF)


def test_link_lifecycle_with_validation_and_audit(operator):
    first = operator.get("/api/v1/grc").json()
    assert first["can_manage"] is True and {"CMDB-01", "CMDB-06"} <= {x["key"] for x in first["catalog"]}
    assert {c["id"] for c in first["grc_controls"]} >= {101, 103, 106} and 150 not in {
        c["id"] for c in first["grc_controls"]}
    r = _link(operator)
    assert r.status_code == 201, r.text
    item = r.json()["item"]
    sid = item["sys_id"]
    assert item["grc_control_label"] == "KTL-0103 Üretim CI sahipliği" and item["frequency"] == "weekly"
    assert item["kind"] == "builtin" and item["title"] == "Sahibi olmayan üretim CI'ı" and item["grc_present"] is True
    for body, status, code in (
            ({}, 409, "bag_var"),                                                  # aynı Evren kontrolü
            ({"control": "CMDB-01"}, 409, "bag_var"),                              # aynı GRC kontrolü: tek kaynak
            ({"control": "CMDB-01", "grc_id": 999}, 422, "grc_kontrolu_gecersiz"),  # GRC listesinde yok
            ({"control": "CMDB-01", "grc_id": 150}, 422, "grc_kontrolu_gecersiz"),  # GRC'de pasif / elle
            ({"control": "CMDB-09", "grc_id": 101}, 422, "kontrol_gecersiz"),
            ({"control": "quality:" + "a" * 32, "grc_id": 101}, 422, "kontrol_gecersiz"),
            ({"control": "CMDB-01", "grc_id": 101, "frequency": "per_run"}, 422, "siklik_gecersiz")):
        kw = {k: v for k, v in body.items() if k not in ("control", "grc_id")}
        res = _link(operator, body.get("control", "CMDB-03"), body.get("grc_id", 103), **kw)
        assert res.status_code == status and res.json()["error"]["code"] == code, (body, res.text)
    short = operator.post("/api/v1/grc/links", json={"control": "CMDB-01", "grc_control_id": 101, "reason": "kısa"},
                          headers=CSRF)
    assert short.status_code == 422
    # Değiştir, duraklat, duraklatılmışta gönderilmez, etkinleştir, şimdi gönder
    p = operator.patch(f"/api/v1/grc/links/{sid}", json={"frequency": "monthly", "reason": "Aylık denetim takvimi"},
                       headers=CSRF)
    assert p.status_code == 200 and p.json()["item"]["frequency_tr"] == "Aylık"
    assert operator.patch(f"/api/v1/grc/links/{sid}", json={"state": "paused", "reason": "GRC bakımda bekletiliyor"},
                          headers=CSRF).json()["item"]["state"] == "paused"
    assert operator.post(f"/api/v1/grc/links/{sid}/send", json={"reason": "Denetçi kanıt istedi"},
                         headers=CSRF).status_code == 409
    operator.patch(f"/api/v1/grc/links/{sid}", json={"state": "active", "reason": "GRC bakımı bitti, devam"},
                   headers=CSRF)
    s = operator.post(f"/api/v1/grc/links/{sid}/send", json={"reason": "Denetçi kanıt istedi"}, headers=CSRF)
    assert s.status_code == 202 and s.json()["item"]["send_requested_by"] == "dev:grc-operator"
    assert operator.patch(f"/api/v1/grc/links/{sid}", json={"reason": "Değişiklik olmadan kayıt"},
                          headers=CSRF).status_code == 422
    with owner() as o:
        actions = [r[0] for r in o.execute("SELECT action FROM audit.security_event WHERE resource = %s ORDER BY id",
                                           (f"grc_link:{sid}",))]
    assert actions == ["grc_link_create", "grc_link_update", "grc_link_update", "grc_link_update", "grc_send_request"]
    # Emekli bağ değişmez; GRC kontrolü yeniden bağlanabilir
    operator.patch(f"/api/v1/grc/links/{sid}", json={"state": "retired", "reason": "Kontrol kapsamdan çıktı"},
                   headers=CSRF)
    assert operator.patch(f"/api/v1/grc/links/{sid}", json={"state": "active", "reason": "Geri almak isterdim"},
                          headers=CSRF).status_code == 409
    again = _link(operator)
    assert again.status_code == 201
    operator.patch(f"/api/v1/grc/links/{again.json()['item']['sys_id']}",
                   json={"state": "retired", "reason": "Test sonunda temizlik"}, headers=CSRF)


def test_reader_sees_but_cannot_manage(reader, operator):
    view = reader.get("/api/v1/grc")
    assert view.status_code == 200 and view.json()["can_manage"] is False
    assert _link(reader, "CMDB-01", 101).status_code == 403
    sid = _link(operator, "CMDB-01", 101).json()["item"]["sys_id"]
    assert reader.post(f"/api/v1/grc/links/{sid}/send", json={"reason": "Okuyucu göndermeye çalıştı"},
                       headers=CSRF).status_code == 403
    assert reader.patch(f"/api/v1/grc/links/{sid}", json={"state": "paused", "reason": "Okuyucu duraklatmak istedi"},
                        headers=CSRF).status_code == 403
    with owner() as o:
        denied = o.execute("""SELECT count(*) FROM audit.security_event WHERE principal = 'dev:grc-okuyucu'
                               AND decision = 'deny' AND action = 'ops_admin:platform'""").fetchone()[0]
    assert denied >= 3
    with make_client(("evren_iam_admin",), "grc-yetkisiz") as nobody:
        assert nobody.get("/api/v1/grc").status_code == 403
    operator.patch(f"/api/v1/grc/links/{sid}", json={"state": "retired", "reason": "Test sonunda temizlik"},
                   headers=CSRF)


def _snapshot(o, content, sha=None):
    return o.execute("""INSERT INTO insight.evidence_snapshot (kind, generated_by, collection_status, content,
                                                              content_sha256)
                        VALUES ('grc_control', 'test', 'complete', %s, %s) RETURNING sys_id""",
                     (Jsonb(content), sha or content_sha256(content))).fetchone()[0]


def test_evidence_download_matches_hash_and_detects_tampering(operator, auditor):
    content = {"report": "grc_control_result", "control": "CMDB-03", "status": "fail", "title": "Örnek",
               "evidence": [{"sys_id": "a" * 32, "name": "srv-ğüşiöç"}]}
    with owner() as o:
        good = _snapshot(o, content)
        bad = _snapshot(o, content, sha="0" * 64)  # içerik ile özet uyuşmuyor (kurcalanmış)
        sid = _link(operator, "CMDB-02", 106).json()["item"]["sys_id"]
        o.execute("""INSERT INTO gov.grc_delivery (link, control, grc_control_id, trigger, snapshot, sha256, status,
                                                   exceptions, body, state, grc_evidence_id, grc_evidence_sha256,
                                                   grc_execution_id, grc_finding_id, sent_at, attempts)
                     VALUES (%s, 'CMDB-02', 106, 'schedule', %s, %s, 'fail', 1, '{}', 'sent', 901, %s, 12, 4, now(), 1)""",
                  (sid, good, content_sha256(content), content_sha256(content)))
    # Kanıt CI adları taşır: CMDB okuma izni olmayan Platform operatörü indiremez, Denetçi indirir
    assert operator.get(f"/api/v1/grc/evidence/{good}").status_code == 403
    r = auditor.get(f"/api/v1/grc/evidence/{good}", params={"download": "true"})
    assert r.status_code == 200 and r.content == canonical(content)
    assert r.headers["X-Evren-Content-SHA256"] == hashlib.sha256(r.content).hexdigest() == content_sha256(content)
    assert r.headers["content-disposition"].startswith('attachment; filename="evren-grc-CMDB-03-')
    t = auditor.get(f"/api/v1/grc/evidence/{bad}")
    assert t.status_code == 409 and t.json()["error"]["code"] == "kanit_bozuk"
    with owner() as o:
        assert o.execute("SELECT count(*) FROM audit.security_event WHERE action = 'grc_evidence_tampered' "
                         "AND resource = %s", (f"evidence_snapshot:{bad}",)).fetchone()[0] == 1
    assert auditor.get("/api/v1/grc/evidence/" + "z" * 32).status_code == 400
    assert auditor.get(f"/api/v1/grc/evidence/{uuid.uuid4().hex}").status_code == 404
    detail = operator.get(f"/api/v1/grc/links/{sid}").json()
    [d] = detail["deliveries"]
    assert d["state_tr"] == "Gönderildi" and d["hash_match"] is True and d["grc_execution_id"] == 12
    assert detail["item"]["last"]["grc_finding_id"] == 4
    operator.patch(f"/api/v1/grc/links/{sid}", json={"state": "retired", "reason": "Test sonunda temizlik"},
                   headers=CSRF)


def test_controls_page_includes_linked_quality_rule(operator):
    with owner() as o:
        rid = o.execute("""INSERT INTO insight.quality_rule (name, check_kind, scope_class, dimension, severity,
                                                             task_title, created_by)
                           VALUES (%s, 'missing_fields', 'cmdb_ci_linux_server', 'completeness', 'medium', 'Eksik',
                                   'test') RETURNING sys_id""", (f"GRC API kural {uuid.uuid4().hex[:6]}",)).fetchone()[0]
        o.execute("""INSERT INTO insight.quality_rule_run (rule, trigger, finished_at, status, in_scope, matched)
                     VALUES (%s, 'manual', now(), 'done', 3, 0)""", (rid,))
    sid = _link(operator, f"quality:{rid}", 106, frequency="daily").json()["item"]["sys_id"]
    with make_client(("evren_reader",), "grc-kontrol-okuyucu") as reader:
        controls = {c["id"]: c for c in reader.get("/api/v1/controls").json()}
    q = controls[f"quality:{rid}"]
    assert q["kind"] == "quality" and q["status"] == "pass" and q["sample_size"] == 3 and q["exceptions"] == 0
    assert {"CMDB-01", "CMDB-06"} <= set(controls)
    operator.patch(f"/api/v1/grc/links/{sid}", json={"state": "retired", "reason": "Test sonunda temizlik"},
                   headers=CSRF)
