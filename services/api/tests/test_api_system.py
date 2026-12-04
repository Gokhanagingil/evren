"""Sistem durumu (U8.1, ADR-0032): bileşen durumları servis nabızlarından ve veritabanından türetilir; Kafka'nın durumu
onu kullanan servislerin bildirdiğidir; yetki yalnızca "platform" okuma izniyle. Nabızlar test içinde sahip rolüyle
yazılır (servislerin yazdığı gibi) ve sonda silinir. Veriler sentetiktir."""
from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from evren_api import create_app
from evren_api.config import Settings
from evren_api.routers.system import AUTH_LABEL, _audit_seals, _backup, _grc, _webhooks, platform_components
from evren_core.opensearch_client import OpenSearchError

from .conftest import make_client

COMPONENTS = {"api", "gates", "database", "migrations", "kafka", "opensearch", "svc_requests", "svc_ingest", "svc_indexer",
              "svc_connector", "svc_gateway", "svc_governance", "svc_sn_sync", "outbox", "webhooks", "grc", "queues", "sources",
              "backup", "history", "audit_seals", "share"}


@pytest.fixture
def beats() -> Iterator[Any]:
    created: list[str] = []

    def make(kind: str, *, seen_ago: int = 0, stopped: bool = False, details: dict[str, Any] | None = None,
             processed: int = 0, failed: int = 0) -> str:
        wid = f"systest-{kind}-{uuid.uuid4().hex[:8]}"
        with psycopg.connect(autocommit=True) as c:
            c.execute("""INSERT INTO ingest.worker_heartbeat (worker_id, started_at, seen_at, stopped_at, processed,
                                                               failed, poll_seconds, kind, details)
                         VALUES (%s, now() - interval '1 hour', now() - %s * interval '1 second',
                                 CASE WHEN %s THEN now() END, %s, %s, 10, %s, %s)""",
                      (wid, seen_ago, stopped, processed, failed, kind, Jsonb(details or {})))
        created.append(wid)
        return wid

    yield make
    with psycopg.connect(autocommit=True) as c:
        c.execute("DELETE FROM ingest.worker_heartbeat WHERE worker_id = ANY(%s)", (created,))


@pytest.fixture(scope="module")
def operator() -> Iterator[TestClient]:
    with make_client(("evren_operator",), "operator") as c:
        yield c


def status(c: TestClient) -> dict[str, Any]:
    r = c.get("/api/v1/system/status")
    assert r.status_code == 200, r.text
    doc = r.json()
    return {**doc, "by_id": {x["id"]: x for x in doc["components"]}}


def test_every_component_is_reported_and_states_follow_heartbeats(operator, beats):
    beats("requests", details={"outbox_publisher": True}, processed=12)
    beats("ingest", details={"kafka": {"ok": True, "lag": 5, "partitions": 3}}, processed=900)
    beats("indexer", details={"kafka": {"ok": True, "lag": 25_000, "partitions": 3}})
    beats("gateway", details={"kafka": {"ok": False}})
    beats("connector", seen_ago=600)  # nabız 10 dakikadır yok, düzgün kapanmadı
    doc = status(operator)
    by = doc["by_id"]
    assert set(by) == COMPONENTS
    assert sum(doc["counts"].values()) == len(COMPONENTS)
    assert by["database"]["state"] == "ok" and by["database"]["summary"].startswith("PostgreSQL ")
    assert by["svc_requests"]["state"] == "ok"
    assert {"label": "Olay yayıncısı", "value": "açık"} in by["svc_requests"]["items"]
    assert by["svc_ingest"]["state"] == "ok" and {"label": "Kafka gecikmesi", "value": "5 kayıt"} in by["svc_ingest"]["items"]
    assert by["svc_indexer"]["state"] == "warn" and "25.000" in by["svc_indexer"]["note"]
    assert by["svc_gateway"]["state"] == "bad" and by["svc_gateway"]["note"] == "Kafka'ya ulaşılamıyor."
    assert by["kafka"]["state"] == "bad" and "Alım geçidi" in by["kafka"]["summary"]
    assert by["svc_connector"]["state"] == "bad" and by["svc_connector"]["summary"].startswith("Yanıt vermiyor")
    assert by["opensearch"]["state"] == "off"  # bu testte OpenSearch yapılandırılmamış: PostgreSQL yedeği
    assert doc["overall"] == "bad" and doc["overall_label"] == "Sorun var"
    assert all(c["state_label"] and c["summary"] for c in doc["components"])


def test_kafka_ok_when_users_report_it_and_off_without_them(operator, beats):
    doc = status(operator)
    if not any(x["state"] == "ok" for x in [doc["by_id"]["svc_gateway"], doc["by_id"]["svc_ingest"],
                                            doc["by_id"]["svc_indexer"]]):
        assert doc["by_id"]["kafka"]["state"] == "off"
    beats("gateway", details={"kafka": {"ok": True}})
    beats("ingest", details={"kafka": {"ok": True, "lag": 0}})
    kafka = status(operator)["by_id"]["kafka"]
    assert kafka["state"] == "ok" and kafka["summary"] == "2 servis bağlı"


def test_stopped_service_and_old_unpublished_events(operator, beats):
    beats("indexer", stopped=True, seen_ago=30)
    beats("requests", details={"outbox_publisher": True})
    with psycopg.connect(autocommit=True) as c:
        (old,), = c.execute("""INSERT INTO events.outbox (aggregate_type, aggregate_id, event_type, payload, created_at)
                               VALUES ('cmdb_ci', 'systest', 'cmdb.ci.changed.v1', '{}', now() - interval '2 hours')
                               RETURNING id""").fetchall()
    try:
        by = status(operator)["by_id"]
        assert by["svc_indexer"]["state"] == "warn" and by["svc_indexer"]["summary"].startswith("Durduruldu")
        assert by["outbox"]["state"] == "bad" and "olay bekliyor" in by["outbox"]["summary"]
    finally:
        with psycopg.connect(autocommit=True) as c:
            c.execute("DELETE FROM events.outbox WHERE id = %s", (old,))


def test_pending_requests_without_a_running_reconciler_are_flagged(operator):
    with psycopg.connect(autocommit=True) as c:
        (wid,), = c.execute("SELECT sys_id FROM cmdb.cmdb_ci LIMIT 1").fetchall()
        (req,), = c.execute("""INSERT INTO ingest.manual_edit (ci_sys_id, attributes, requested_by)
                               VALUES (%s, '{"comments": "systest"}', 'systest') RETURNING sys_id""",
                            (wid,)).fetchall()
    try:
        by = status(operator)["by_id"]
        if by["svc_requests"]["state"] != "ok":
            assert by["queues"]["state"] == "warn" and "uzlaştırıcı çalışmıyor" in by["queues"]["summary"]
    finally:
        with psycopg.connect(autocommit=True) as c:
            c.execute("DELETE FROM ingest.manual_edit WHERE sys_id = %s", (req,))


def test_migration_ledger_detects_pending_and_changed_files(operator):
    with psycopg.connect(autocommit=True) as c:
        if c.execute("SELECT count(*) FROM meta.schema_migration").fetchone()[0]:
            pytest.skip("Göç defteri dolu (göç aracıyla kurulmuş veritabanı): bu senaryo boş defter ister")
        assert status(operator)["by_id"]["migrations"]["state"] == "warn"  # boş defter: izlenmiyor
        c.execute("INSERT INTO meta.schema_migration (version, sha256) VALUES ('0001_core', repeat('0', 64))")
        try:
            mig = status(operator)["by_id"]["migrations"]
            assert mig["state"] == "bad" and "0001_core" in mig["summary"]  # uygulanmış dosya değişmiş
        finally:
            c.execute("DELETE FROM meta.schema_migration WHERE version = '0001_core'")


class FakeSearch:
    def __init__(self, status: str = "green", docs: int | None = None, fail: bool = False) -> None:
        self.status, self.docs, self.fail = status, docs, fail

    def request(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        if self.fail:
            raise OpenSearchError("test", 503)
        if path == "/_cluster/health":
            return {"status": self.status, "number_of_nodes": 1}
        return {"count": self.docs}


def test_opensearch_health_and_index_drift():
    env = {"EVREN_AUTH_MODE": "dev", "EVREN_DEV_ROLES": "evren_operator", "EVREN_DB_POOL_SIZE": "2"}
    with psycopg.connect(autocommit=True) as c:
        cis = c.execute("SELECT count(*) FROM cmdb.cmdb_ci").fetchone()[0]
    cases = [(FakeSearch(docs=cis), "ok"), (FakeSearch("yellow", cis), "warn"), (FakeSearch(docs=cis - 500), "warn"),
             (FakeSearch("red", cis), "bad"), (FakeSearch(fail=True), "bad")]
    for fake, expected in cases:
        with TestClient(create_app(Settings.from_env(env), search_client=fake)) as c:
            os_ = status(c)["by_id"]["opensearch"]
            assert os_["state"] == expected, (fake.status, fake.docs, os_)
    assert "geride" in os_["summary"] or os_["summary"] == "Ulaşılamıyor"


def test_only_platform_readers_see_system_status():
    for roles, code in ((("evren_reader",), 403), (("evren_cmdb_editor",), 403), (("evren_data_steward",), 200),
                        (("evren_auditor",), 200), (("evren_operator",), 200)):
        with make_client(roles, "yetki-testi") as c:
            assert c.get("/api/v1/system/status").status_code == code, roles
            assert c.get("/api/v1/me").json()["can"]["system"] is (code == 200)


def test_backup_component_reads_events_archive_and_drills():
    """Yedekleme bileşeni (A1.1, ADR-0057): kayıtlar ops.backup_event'e yalnızca ekleme yapılabildiği için senaryo
    geri alınan bir işlemde kurulur; WAL arşivi bu test kümesinde kapalıdır."""
    with psycopg.connect() as c, c.cursor() as cur:
        cur.execute("SELECT now(), current_setting('archive_mode') <> 'off'")
        now, archive_on = cur.fetchone()
        if cur.execute("SELECT count(*) FROM ops.backup_event").fetchone()[0] or archive_on:
            pytest.skip("Bu veritabanında yedekleme kurulu: boş başlangıç gereken senaryo")
        off = _backup(cur, now)
        assert off["state"] == "off" and off["summary"] == "Yedekleme kurulmadı"

        def add(kind: str, status: str, hours_ago: float, details: dict[str, Any] | None = None) -> None:
            cur.execute("""INSERT INTO ops.backup_event (kind, status, backup_id, started_at, finished_at, actor,
                                                         size_bytes, details)
                           VALUES (%s, %s, '20261130T010000Z', now() - %s * interval '1 hour',
                                   now() - %s * interval '1 hour', 'tool:test', 52428800, %s)""",
                        (kind, status, hours_ago, hours_ago, Jsonb(details or {})))

        add("base", "ok", 2)
        add("drill", "ok", 24, {"seconds": 754.0, "checks": [{"label": "Göçler", "ok": True}]})
        comp = _backup(cur, now)
        items = {i["label"]: i["value"] for i in comp["items"]}
        # WAL arşivi kapalı: yalnızca temel yedeğin anına dönülebilir → dikkat
        assert comp["state"] == "warn" and "WAL arşivi kapalı" in comp["summary"]
        assert items["Son başarılı temel yedek"].startswith("2 sa önce · 20261130T010000Z · 50,0 MB")
        assert items["Son geri yükleme tatbikatı"] == "24 sa önce · başarılı · 12 dk 34 sn"
        assert items["WAL arşivi"] == "kapalı" and items["Hedef"] == "RPO 15 dakika · RTO 4 saat"
        add("drill", "failed", 1, {"seconds": 30, "checks": [{"label": "Göçler", "ok": True},
                                                             {"label": "Denetim izi mühür zinciri", "ok": False}]})
        add("base", "failed", 0.5, {"error": "depo dolu"})
        comp = _backup(cur, now)
        items = {i["label"]: i["value"] for i in comp["items"]}
        assert comp["state"] == "bad"
        assert items["Başarısız denetim"] == "Denetim izi mühür zinciri"
        assert "Son temel yedek denemesi başarısız." in comp["summary"] + (comp["note"] or "")
        assert "Son geri yükleme tatbikatı başarısız." in comp["summary"] + (comp["note"] or "")
        assert "depo dolu" not in str(comp)  # araç hatası yalnızca aracın günlüğünde
        assert items["Son geri yükleme tatbikatı"] == "60 dk önce · BAŞARISIZ · 30 sn"
        c.rollback()


def test_single_active_services_show_active_and_standby_instances(operator, beats):
    """Görev çalışanı ve replika tek etkin örnekle çalışır (ADR-0057): bekleyen örnek sorun değildir; hepsi
    bekliyorsa dikkat."""
    beats("sn_sync", details={"role": "standby", "mode": "shadow", "connection": "ServiceNow", "states": {}})
    sn = status(operator)["by_id"]["svc_sn_sync"]
    assert sn["state"] == "warn" and sn["summary"] == "Etkin örnek yok: hepsi bekliyor"
    beats("sn_sync", details={"role": "active", "mode": "active", "connection": "ServiceNow",
                              "states": {"in_sync": 3}})
    sn = status(operator)["by_id"]["svc_sn_sync"]
    items = {i["label"]: i["value"] for i in sn["items"]}
    assert sn["state"] == "ok" and sn["summary"] == "1 etkin, 1 bekleyen örnek"
    assert items["Etkin / bekleyen örnek"] == "1 / 1" and items["Mod"] == "Etkin"   # ayrıntı etkin örnekten


def test_webhook_component_counts_backlog_and_suspended_subscriptions():
    """Olay abonelikleri bileşeni (A1.3, ADR-0059): askıdaki abonelik ve eski bekleyen teslim dikkat ister;
    duraklatılmış aboneliğin biriken teslimi gecikme sayılmaz. Senaryo geri alınan işlemde kurulur."""
    with psycopg.connect() as conn, conn.transaction(force_rollback=True), conn.cursor() as cur:
        now = cur.execute("SELECT now()").fetchone()[0]
        cur.execute("UPDATE events.webhook_subscription SET status = 'paused'")
        cur.execute("DELETE FROM events.webhook_delivery")
        cur.execute("DELETE FROM events.webhook_subscription")
        assert _webhooks(cur, now)["state"] == "off"

        def sub(name: str, status: str) -> str:
            return cur.execute("""INSERT INTO events.webhook_subscription (name, url, event_types, role, status,
                                                                            secret_enc, secret_fingerprint, created_by)
                                  VALUES (%s, 'https://alici.ornek.test/x', '{cmdb.ci.changed.v1}', 'evren_integration',
                                          %s, '\\x00', '0123456789ab', 'test') RETURNING sys_id""",
                               (name, status)).fetchone()[0]

        active, paused = sub("ITSM", "active"), sub("Bakımda", "paused")
        cur.execute("""INSERT INTO events.webhook_delivery (subscription, kind, status, attempts, delivered_at, created_at)
                       VALUES (%s, 'ping', 'delivered', 2, now(), now()), (%s, 'ping', 'pending', 0, NULL, now()),
                              (%s, 'ping', 'pending', 0, NULL, now() - interval '3 hours')""",
                    (active, active, paused))
        comp = _webhooks(cur, now)
        items = {i["label"]: i["value"] for i in comp["items"]}
        assert comp["state"] == "ok" and comp["summary"].startswith("1 etkin abonelik")
        assert items["Etkin / duraklatılmış / askıda"] == "1 / 1 / 0" and items["Teslim bekleyen"] == "1"
        assert items["Biriken (duraklatılmış veya askıda)"] == "1" and items["Son 24 saatte başarısız deneme"] == "1"
        sub("Kırık alıcı", "suspended")
        cur.execute("""INSERT INTO events.webhook_delivery (subscription, kind, created_at)
                       VALUES (%s, 'ping', now() - interval '2 hours')""", (active,))
        comp = _webhooks(cur, now)
        assert comp["state"] == "warn" and "Kırık alıcı" in comp["summary"] and "2 teslim bekliyor" in comp["note"]


def test_grc_component_shows_mode_backlog_and_rejections():
    """GRC Platformu aktarımı bileşeni (A1.5, ADR-0061): bağ yoksa kapalı; aktarım kapalıyken veya reddedilen ve uzun
    süredir bekleyen gönderim varken dikkat ister. Senaryo geri alınan işlemde kurulur."""
    with psycopg.connect() as conn, conn.transaction(force_rollback=True), conn.cursor() as cur:
        now = cur.execute("SELECT now()").fetchone()[0]
        cur.execute("UPDATE gov.grc_link SET state = 'retired'")
        assert _grc(cur, now, {})["state"] == "off"
        link = cur.execute("""INSERT INTO gov.grc_link (control, grc_control_id, frequency, note, created_by)
                              VALUES ('CMDB-03', 103, 'weekly', 'Sistem durumu testi', 'test') RETURNING sys_id""").fetchone()[0]
        cur.execute("""INSERT INTO ingest.worker_heartbeat (worker_id, started_at, seen_at, poll_seconds, kind, details)
                       VALUES ('grc-test', now(), now() + interval '1 hour', 30, 'governance', '{"grc": "açık"}')""")
        comp = _grc(cur, now, {})
        assert comp["state"] == "ok" and comp["summary"].startswith("1 bağlı kontrol")
        snap = cur.execute("""INSERT INTO insight.evidence_snapshot (kind, generated_by, collection_status, content,
                                                                    content_sha256)
                              VALUES ('grc_control', 'test', 'complete', '{}', %s) RETURNING sys_id""",
                           ("0" * 64,)).fetchone()[0]
        for state, age in (("rejected", "1 hour"), ("pending", "8 hours")):
            cur.execute("""INSERT INTO gov.grc_delivery (link, control, grc_control_id, trigger, snapshot, sha256, status,
                                                         body, state, created_at)
                           VALUES (%s, 'CMDB-03', 103, 'schedule', %s, %s, 'pass', '{}', %s, now() - %s::interval)""",
                        (link, snap, "0" * 64, state, age))
        comp = _grc(cur, now, {})
        items = {i["label"]: i["value"] for i in comp["items"]}
        assert comp["state"] == "warn" and "reddedildi" in comp["summary"] and "6 saatten" in comp["note"]
        assert items["Kip"] == "açık" and items["Gönderilecek"] == "1" and items["Son 7 günde reddedilen"] == "1"
        cur.execute("UPDATE ingest.worker_heartbeat SET details = '{\"grc\": \"kapalı\"}' WHERE worker_id = 'grc-test'")
        assert "GRC adresi tanımlı değil" in _grc(cur, now, {})["summary"]


def test_audit_seal_component_follows_sealing_and_verification():
    """Denetim izi mühürleri (D1.1): mühür yoksa ya da eskiyse dikkat, doğrulanamayan mühür varsa sorun. Senaryo geri
    alınan işlemde kurulur (mühürler yalnız eklenir)."""
    with psycopg.connect() as c, c.cursor() as cur:
        cur.execute("SELECT now()")
        now = cur.fetchone()[0]
        if cur.execute("""SELECT count(*) FROM audit.seal_check
                           WHERE NOT ok AND checked_at > now() - interval '30 days'""").fetchone()[0]:
            pytest.skip("Bu veritabanında doğrulanamayan mühür var: temiz başlangıç gereken senaryo")
        before = _audit_seals(cur, now)
        assert before["state"] in ("ok", "warn")
        h = "a" * 64

        def seal(hours_ago: float) -> int:
            cur.execute("""INSERT INTO audit.seal (stream, period_start, period_end, row_count, digest, prev_chain,
                                                   chain, sealed_by)
                           VALUES ('security', now() - (%s + 1) * interval '1 hour', now() - %s * interval '1 hour',
                                   0, %s, %s, %s, 'test') RETURNING id""", (hours_ago, hours_ago, h, h, h))
            return cur.fetchone()[0]

        sid = seal(0.5)
        fresh = _audit_seals(cur, now)
        assert fresh["state"] == "ok" and fresh["summary"].startswith("Son mühür") and "bozulma yok" in fresh["summary"]
        cur.execute("INSERT INTO audit.seal_check (seal, checked_by, ok, problem) VALUES (%s, 'test', false, 'x')",
                    (sid,))
        broken = _audit_seals(cur, now)
        assert broken["state"] == "bad" and broken["summary"] == "Son 30 günde 1 mühür doğrulanamadı"
        assert "Bütünlük" in broken["note"]
        c.rollback()


def test_platform_components_are_shared_with_the_smoke_check_and_auth_is_labelled(operator):
    """Duman testi (tools/smoke_check.py --database) sistem durumu sayfasıyla aynı bileşenleri hesaplar."""
    with psycopg.connect() as c, c.cursor() as cur:
        cur.execute("SELECT now()")
        ids = {x["id"] for x in platform_components(cur, cur.fetchone()[0])}
    assert ids == COMPONENTS - {"api", "gates", "opensearch"}  # kapılar API ayarından (veritabanında değil)
    api = status(operator)["by_id"]["api"]
    assert {"label": "Kimlik doğrulama", "value": "geliştirme (dev)"} in api["items"]
    assert AUTH_LABEL["local"] == "yerel hesap (parola)" and AUTH_LABEL["entra"] == "Entra ID"


def test_data_sharing_component_lists_consumers_and_support_freshness(operator):
    """P2 (ADR-0108): tüketici yoksa "bu kurulumda yok"; açık tüketici ve taze destek sonu değerleriyle "çalışıyor";
    değerler eskiyse "dikkat"; kapatılan tüketici "kapalı" görünür. Kayıt sahip rolüyle yazılır (araç), API yalnız okur."""
    import uuid

    tag = uuid.uuid4().hex[:8]

    def share() -> dict[str, Any]:
        return status(operator)["by_id"]["share"]

    with psycopg.connect(autocommit=True) as c:
        c.execute("DELETE FROM meta.share_consumer WHERE name LIKE 'stt%'")
        if not c.execute("SELECT 1 FROM meta.share_consumer WHERE enabled").fetchone():
            assert share()["state"] == "off" and "Kayıtlı tüketici yok" in share()["summary"]
        try:
            c.execute("""INSERT INTO meta.share_consumer (role_name, name, description, classes, updated_by)
                         VALUES (%s, %s, 'ITSM sınaması', ARRAY['cmdb_ci_server'], 'sinama'),
                                (%s, %s, 'Kapalı sınama', NULL, 'sinama')""",
                      (f"evren_share_stt{tag}a", f"stt{tag}a", f"evren_share_stt{tag}b", f"stt{tag}b"))
            c.execute("UPDATE meta.share_consumer SET enabled = false WHERE name = %s", (f"stt{tag}b",))
            c.execute("UPDATE gov.ci_support_run SET computed_at = now(), items = 12 WHERE id = 1")
            got = share()
            assert got["state"] == "ok" and f"stt{tag}a" in got["summary"]
            items = {i["label"]: i["value"] for i in got["items"]}
            assert items[f"stt{tag}a"] == "ITSM sınaması — cmdb_ci_server (alt sınıflarıyla); sağlayıcının kendi " \
                                          "CI'ları ve bütün müşterilerin CI'ları; emekli CI'lar dahil."
            assert items[f"stt{tag}b"] == "kapalı (giriş kapandı)"
            assert items["Sözleşme"] == "share_v1 · sürüm 1.0" and items["Destek sonu değerleri"].startswith("12 CI · ")
            assert "tools/share_consumers.py" in got["note"]
            c.execute("UPDATE gov.ci_support_run SET computed_at = now() - interval '5 hours' WHERE id = 1")
            assert share()["state"] == "warn"
        finally:
            c.execute("DELETE FROM meta.share_consumer WHERE name LIKE %s", (f"stt{tag}%",))
            c.execute("UPDATE gov.ci_support_run SET computed_at = NULL, items = 0 WHERE id = 1")
