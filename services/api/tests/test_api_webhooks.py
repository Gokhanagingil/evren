"""Olay aboneliği yönetimi (A1.3, ADR-0059): oluşturma (sır bir kez), doğrulama (https, yasak adres, olay türü,
sınıf, yalnız makine rolü), duraklatma ve sürdürme, sır yenileme, sınama, teslim geçmişi, yeniden gönderme, izinler,
anahtarsız kurulum ve güvenlik olayları. Anahtar test içinde üretilir; alıcı adresleri ağ gerektirmez."""
from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from evren_api import create_app
from evren_api.config import Settings
from evren_core.webhooks import secret_fingerprint

from .conftest import CSRF


def _client(tmp_path_factory, roles: tuple[str, ...], user: str, *, key: bool = True) -> TestClient:
    env = {"EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": ",".join(roles), "EVREN_DEV_USER": user,
           "EVREN_DB_POOL_SIZE": "2", "EVREN_WEBHOOK_ALLOWED_HOSTS": "10.9.8.7"}
    if key:
        path = tmp_path_factory.mktemp("webhook") / "anahtar"
        path.write_text(Fernet.generate_key().decode())
        env["EVREN_WEBHOOK_KEY_FILE"] = str(path)
    return TestClient(create_app(Settings.from_env(env)))


@pytest.fixture(scope="module")
def operator(tmp_path_factory) -> Iterator[TestClient]:
    with _client(tmp_path_factory, ("evren_operator",), "webhook-operator") as c:
        yield c


def _new(c: TestClient, **kw) -> dict:
    body = {"name": f"ITSM {uuid.uuid4().hex[:6]}", "url": "https://93.184.216.34/evren/olay",
            "event_types": ["cmdb.ci.changed.v1"], **kw}
    r = c.post("/api/v1/webhooks", json=body, headers=CSRF)
    assert r.status_code == 201, r.text
    return r.json()


def test_create_shows_the_secret_once_and_list_never_does(operator):
    doc = _new(operator, classes=["cmdb_ci_server"], event_types=["cmdb.ci.created.v1", "cmdb.ci.changed.v1"])
    item, secret = doc["item"], doc["secret"]
    assert secret.startswith("whsec_") and item["secret_fingerprint"] == secret_fingerprint(secret)
    assert item["role"] == "evren_integration" and item["status"] == "active" and item["classes"] == ["cmdb_ci_server"]
    listing = operator.get("/api/v1/webhooks").json()
    assert secret not in str(listing) and listing["configured"] and listing["can_manage"]
    assert any(i["sys_id"] == item["sys_id"] for i in listing["items"])
    assert {t["id"] for t in listing["event_types"]} == {"cmdb.ci.created.v1", "cmdb.ci.changed.v1",
                                                         "evren.ci.split.v1", "evren.ci.merged.v1",
                                                         "evren.ci.unmerged.v1"}
    assert [r["name"] for r in listing["roles"]] == ["evren_integration"]       # yalnız makine rolleri
    with psycopg.connect() as c:
        enc = c.execute("SELECT secret_enc FROM events.webhook_subscription WHERE sys_id = %s",
                        (item["sys_id"],)).fetchone()[0]
        ev = c.execute("""SELECT detail FROM audit.security_event WHERE action = 'webhook_create' AND resource = %s""",
                       (f"webhook:{item['sys_id']}",)).fetchone()[0]
    assert secret.encode() not in bytes(enc)                                    # veritabanında şifreli
    assert ev["host"] == "93.184.216.34" and "secret" not in str(ev)


@pytest.mark.parametrize(("change", "code", "needle"), [
    ({"url": "http://93.184.216.34/x"}, "adres_gecersiz", "Yalnız https"),
    ({"url": "https://127.0.0.1/x"}, "adres_gecersiz", "loopback"),
    ({"url": "https://169.254.169.254/latest"}, "adres_gecersiz", "meta-verisi"),
    ({"url": "https://192.168.10.5/x"}, "adres_gecersiz", "izin listesindeki"),
    ({"url": "https://kim:parola@93.184.216.34/x"}, "adres_gecersiz", "kullanıcı bilgisi"),
    ({"event_types": ["audit.security_event"]}, "olay_turu_gecersiz", "tanınmayan"),
    ({"classes": ["cmdb_ci_yok"]}, "sinif_gecersiz", "cmdb_ci_yok"),
    ({"role": "evren_reader"}, "rol_gecersiz", "makine rolüne"),
    ({"role": "evren_sn_sync"}, "rol_gecersiz", "makine rolüne"),
])
def test_validation(operator, change, code, needle):
    body = {"name": f"Hatalı {uuid.uuid4().hex[:6]}", "url": "https://93.184.216.34/x",
            "event_types": ["cmdb.ci.changed.v1"], **change}
    r = operator.post("/api/v1/webhooks", json=body, headers=CSRF)
    assert r.status_code == 422 and r.json()["error"]["code"] == code, r.text
    assert needle in r.json()["error"]["message"]


def test_allowlisted_private_address_and_unresolvable_name_are_accepted(operator):
    _new(operator, url="https://10.9.8.7/evren")                               # kurum izin listesinde
    _new(operator, url="https://alici.ornek.test/evren")                       # şimdi çözülemiyor: teslimde denenir


def test_pause_resume_rotate_ping_and_resend(operator):
    item = _new(operator)["item"]
    sid = item["sys_id"]
    r = operator.patch(f"/api/v1/webhooks/{sid}", json={"status": "paused"}, headers=CSRF)
    assert r.status_code == 200 and r.json()["item"]["status"] == "paused"
    with psycopg.connect(autocommit=True) as c:   # görev çalışanı askıya almış gibi
        c.execute("""UPDATE events.webhook_subscription SET status = 'suspended', failures = 10,
                            next_try_at = now() + interval '1 hour', last_error = 'Alıcı 503 döndü' WHERE sys_id = %s""",
                  (sid,))
    resumed = operator.patch(f"/api/v1/webhooks/{sid}", json={"status": "active"}, headers=CSRF).json()["item"]
    assert (resumed["status"], resumed["failures"], resumed["next_try_at"], resumed["last_error"]) == (
        "active", 0, None, None)
    rotated = operator.post(f"/api/v1/webhooks/{sid}/secret", headers=CSRF).json()
    assert rotated["item"]["secret_fingerprint"] == secret_fingerprint(rotated["secret"]) != item["secret_fingerprint"]
    assert rotated["previous_valid_until"] and rotated["item"]["previous_secret_until"]    # öntanımlı 24 saat geçiş
    assert "24 saat" in rotated["message"]
    now_only = operator.post(f"/api/v1/webhooks/{sid}/secret?grace_hours=0", headers=CSRF).json()
    assert now_only["previous_valid_until"] is None and now_only["item"]["previous_secret_until"] is None
    assert "hemen geçersiz" in now_only["message"]
    assert operator.post(f"/api/v1/webhooks/{sid}/secret?grace_hours=200", headers=CSRF).status_code == 422
    ping = operator.post(f"/api/v1/webhooks/{sid}/ping", headers=CSRF)
    assert ping.status_code == 202
    hist = operator.get(f"/api/v1/webhooks/{sid}/deliveries").json()["items"]
    assert hist[0]["kind"] == "ping" and hist[0]["status_label"] == "Gönderilecek"
    again = operator.post(f"/api/v1/webhooks/{sid}/deliveries/{hist[0]['id']}/resend", headers=CSRF)
    assert again.status_code == 202
    hist = operator.get(f"/api/v1/webhooks/{sid}/deliveries").json()["items"]
    assert hist[0]["resent_from"] == hist[1]["id"] and hist[0]["requested_by"]
    assert operator.post(f"/api/v1/webhooks/{sid}/deliveries/999999999/resend", headers=CSRF).status_code == 404
    renamed = operator.patch(f"/api/v1/webhooks/{sid}", json={"url": "https://93.184.216.35/yeni"}, headers=CSRF)
    assert renamed.json()["item"]["url"] == "https://93.184.216.35/yeni"
    with psycopg.connect() as c:
        actions = [r[0] for r in c.execute("""SELECT action FROM audit.security_event WHERE resource = %s ORDER BY id""",
                                           (f"webhook:{sid}",)).fetchall()]
    assert actions == ["webhook_create", "webhook_update", "webhook_update", "webhook_secret_rotate", "webhook_secret_rotate",
                       "webhook_ping",
                       "webhook_resend", "webhook_update"]
    dup = operator.post("/api/v1/webhooks", json={"name": item["name"], "url": "https://93.184.216.34/x",
                                                  "event_types": ["cmdb.ci.changed.v1"]}, headers=CSRF)
    assert dup.status_code == 409


def test_permissions_and_missing_key(tmp_path_factory, operator):
    sid = _new(operator)["item"]["sys_id"]
    with _client(tmp_path_factory, ("evren_reader",), "webhook-okur") as c:
        assert c.get("/api/v1/webhooks").status_code == 403
    with _client(tmp_path_factory, ("evren_auditor",), "webhook-denetci") as c:
        doc = c.get("/api/v1/webhooks").json()
        assert doc["can_manage"] is False and c.get(f"/api/v1/webhooks/{sid}/deliveries").status_code == 200
        assert c.post("/api/v1/webhooks", json={"name": "x", "url": "https://93.184.216.34/x",
                                                "event_types": ["cmdb.ci.changed.v1"]}, headers=CSRF).status_code == 403
        assert c.post(f"/api/v1/webhooks/{sid}/secret", headers=CSRF).status_code == 403
    with _client(tmp_path_factory, ("evren_operator",), "webhook-anahtarsiz", key=False) as c:
        assert c.get("/api/v1/webhooks").json()["configured"] is False
        r = c.post("/api/v1/webhooks", json={"name": "Anahtarsız", "url": "https://93.184.216.34/x",
                                             "event_types": ["cmdb.ci.changed.v1"]}, headers=CSRF)
        assert r.status_code == 409 and r.json()["error"]["code"] == "webhook_anahtari_yok"
    assert operator.post("/api/v1/webhooks", json={"name": "x", "url": "https://93.184.216.34/x",
                                                   "event_types": ["cmdb.ci.changed.v1"]}).status_code == 403  # CSRF
