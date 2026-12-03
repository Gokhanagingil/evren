"""Entegrasyon kapıları (D1.3, ADR-0095 §6, ADR-0097): belirteçle girilen kapı yalnız adıyla kaydedilmiş tüketiciye
açılır. Belirteç geçerli olsa bile istemci uygulaması (azp) kayıtlı değilse 403 ``kapi_kapali``; ret denetim izinde."""
from __future__ import annotations

import uuid

import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from evren_api.app import create_app
from evren_api.config import ConfigError, Settings
from evren_api.entra import Entra

from .test_api_mcp import CONSUMER, access_token, consumers_file, rpc
from .test_entra import CLIENT, CONFIG, TENANT, FakeJwks

OTHER = "0d0d0d0d-1111-4222-8333-555555555555"


def _client(consumers: str | None) -> TestClient:
    env = {"EVREN_AUTH_MODE": "entra", "EVREN_COOKIE_SECURE": "1", "EVREN_SESSION_KEY": Fernet.generate_key().decode(),
           "EVREN_ENTRA_TENANT_ID": TENANT, "EVREN_ENTRA_CLIENT_ID": CLIENT, "EVREN_ENTRA_AUTH_CONTEXT": "c1",
           "EVREN_ENTRA_REDIRECT_URI": CONFIG.redirect, "EVREN_ENTRA_CLIENT_SECRET": "x" * 32, "EVREN_DB_POOL_SIZE": "2"}
    if consumers is not None:
        env["EVREN_INTEGRATION_CONSUMERS_FILE"] = consumers
    settings = Settings.from_env(env)
    return TestClient(create_app(settings, entra=Entra(settings.entra, jwks=FakeJwks())), base_url="https://evren.ornek.test")


def _auth(**claims):
    return {"authorization": f"Bearer {access_token(oid=str(uuid.uuid4()), **claims)}"}


def _closed(r, *, sn: bool = False) -> bool:
    if r.status_code != 403:
        return False
    body = r.json()
    return body["status"] == "failure" if sn else body["error"]["code"] == "kapi_kapali"


def test_without_registry_every_token_gate_is_closed():
    """Kayıt verilmemiş kurulum (üretimin öntanımlısı): geçerli belirteç de olsa üç kapı kapalı."""
    with _client(None) as c:
        assert _closed(c.get("/api/v1/me", headers=_auth()))
        assert _closed(c.get("/api/now/table/cmdb_ci", headers=_auth()), sn=True)
        assert _closed(rpc(c, "tools/list", headers=_auth()))
        assert c.get("/api/v1/me").status_code == 401                     # belirteçsiz: önce kimlik


def test_consumer_opens_only_its_own_gates(tmp_path_factory):
    with _client(consumers_file(tmp_path_factory, f"kurum-mcp {CONSUMER} mcp\n")) as c:
        ok = rpc(c, "tools/list", headers=_auth())
        assert ok.status_code == 200 and ok.json()["result"]["tools"]
        assert _closed(c.get("/api/v1/me", headers=_auth()))
        assert _closed(c.get("/api/now/table/cmdb_ci", headers=_auth()), sn=True)
        # Kayıtsız uygulama ya da istemci kimliği taşımayan belirteç: MCP de kapalı
        assert _closed(rpc(c, "tools/list", headers=_auth(azp=OTHER)))
        assert _closed(rpc(c, "tools/list", headers=_auth(azp=None)))


def test_unregistered_client_is_audited_once_per_gate(tmp_path_factory):
    client = str(uuid.uuid4())
    with _client(consumers_file(tmp_path_factory)) as c:
        for _ in range(3):
            assert _closed(c.get("/api/v1/me", headers=_auth(azp=client)))
        assert _closed(rpc(c, "tools/list", headers=_auth(azp=client)))
    with psycopg.connect() as conn:
        rows = conn.execute("""SELECT resource, decision, detail->>'client', principal FROM audit.security_event
                                WHERE action = 'gate_denied' AND detail->>'client' = %s ORDER BY resource""",
                            (client,)).fetchall()
    assert [(r[0], r[1], r[2]) for r in rows] == [("mcp", "deny", client), ("rest", "deny", client)]
    assert all(r[3].startswith("entra:") for r in rows)


def test_registered_consumer_still_needs_roles_and_cannot_write(tmp_path_factory):
    """Kapı açık olmak yetki vermez: roller belirteçten, yazma yine yok (ADR-0064)."""
    with _client(consumers_file(tmp_path_factory, f"self-servis {CONSUMER} rest\n")) as c:
        me = c.get("/api/v1/me", headers=_auth(roles=None))
        assert me.status_code == 200 and me.json()["roles"] == []
        assert c.get("/api/v1/ci", headers=_auth(roles=None)).status_code == 403
        w = c.post("/api/v1/proposals", json={"kind": "ci_update"}, headers={**_auth(), "X-Evren-Request": "1"})
        assert w.status_code == 403 and w.json()["error"]["code"] == "belirtecle_yazma_yok"


def test_malformed_registry_stops_the_service(tmp_path_factory):
    with pytest.raises(ConfigError, match="bilinmeyen kapı"):
        _client(consumers_file(tmp_path_factory, f"grc {CONSUMER} rest,ingest\n"))


def test_system_status_shows_gates_and_their_consumers(tmp_path_factory):
    """İşletmeci hangi kapının kime açık olduğunu sistem durumunda görür (sır değil; istemci kimliği gösterilmez)."""
    from .conftest import make_client

    with make_client(("evren_operator",), "kapi-operator") as dev:
        gates = next(c for c in dev.get("/api/v1/system/status").json()["components"] if c["id"] == "gates")
        assert gates["state"] == "off" and "Geliştirme" in gates["summary"]
    with _client(consumers_file(tmp_path_factory, f"kurum-mcp {CONSUMER} mcp\n")) as c:
        app = c.app
    from evren_api.routers.system import _gates

    comp = _gates(app.state.settings)
    assert comp["state"] == "ok" and comp["summary"].startswith("1 kapı")
    values = {i["label"]: i["value"] for i in comp["items"]}
    assert values["Evren MCP sunucusu"] == "açık: kurum-mcp" and values["REST okuma (belirteçle)"] == "kapalı"
    assert CONSUMER not in str(comp)
    with _client(None) as closed:
        assert _gates(closed.app.state.settings)["state"] == "off"
