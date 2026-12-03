"""CMDB taban çizgisi (B1, F1-49, ADR-0104): kapsamlı taban, geçmişten yeniden kurma ve özet doğrulaması, karşılaştırma
(eklenen, çıkan, değişen; nedenleriyle), dört gözlü onay, emeklilik, kapsam hataları, değişmezlik. Geçmiş gerçek
uzlaştırıcıyla oluşur; veriler sentetiktir."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from evren_core.envelope import IngestRecord, RelationRef
from evren_core.metadata import load_metadata
from evren_reconciler import ReconcilerStore

from .conftest import make_client
from .scenarios import REPO

DEP = "Depends on::Used by"
MANAGER = ("evren_reader", "evren_config_manager")
CSRF = {"X-Evren-Request": "1"}


@pytest.fixture(scope="module")
def ayse():
    with make_client(MANAGER, "ayse.taban") as c:
        yield c


@pytest.fixture(scope="module")
def mehmet():
    with make_client(MANAGER, "mehmet.taban") as c:
        yield c


class Estate:
    """Sentetik kapsam: bsl-<etiket>-web/db/cache (BMC), web → db ilişkisi; sonra değişiklikler."""

    def __init__(self) -> None:
        self.tag = uuid.uuid4().hex[:6]
        self.md = load_metadata(REPO / "metadata")
        self.conn = psycopg.connect(autocommit=True)
        self.conn.execute("SET ROLE evren_app_reconciler")
        self.store = ReconcilerStore(self.conn, self.md)

    def run(self, os_name: str, deps: list[str], extra: tuple[str, ...] = ()) -> dict[str, str]:
        rid = self.store.start_run(uuid.uuid4(), "BMC")
        out = {}
        for k in ("web", "db", "cache", *extra):
            attrs = {"name": f"bsl-{self.tag}-{k}", "serial_number": f"BSL{self.tag.upper()}{k.upper()}"}
            rels = []
            if k == "web":
                attrs["os"] = os_name
                rels = [RelationRef(type=DEP, direction="parent", target_source_key=f"bsl-{self.tag}-{d}") for d in deps]
            out[k] = self.store.apply(IngestRecord(data_source="BMC", run_id=rid, source_key=f"bsl-{self.tag}-{k}",
                                                   class_hint="cmdb_ci_linux_server", observed_at=datetime.now(UTC),
                                                   attributes=attrs, relations=rels)).ci_sys_id
        self.store.finish_run(rid)
        return out

    def owner(self, query: str, *params) -> None:
        self.conn.execute("RESET ROLE")
        self.conn.execute(query, params)
        self.conn.execute("SET ROLE evren_app_reconciler")

    @property
    def scope(self) -> dict:
        return {"kind": "query", "value": f"nameSTARTSWITHbsl-{self.tag}", "class": "cmdb_ci_linux_server"}


def test_baseline_is_rebuilt_from_history_and_compared_with_reasons(ayse, reader):
    e = Estate()
    ids = e.run("RHEL 8", ["db"])
    prev = ayse.post("/api/v1/baselines/preview", json={"scope": e.scope}, headers=CSRF).json()
    assert prev["valid"] is True and prev["count"] == 3 and prev["scope_text"].endswith(f"sorgu: nameSTARTSWITHbsl-{e.tag}")
    r = ayse.post("/api/v1/baselines", json={"name": f"Bordro sunucuları {e.tag}", "scope": e.scope,
                                             "description": "Değişiklik öncesi"}, headers=CSRF)
    assert r.status_code == 201, r.text
    b = r.json()
    assert (b["member_count"], b["relation_count"], b["state"], b["created_by"]) == (3, 1, "draft", "dev:ayse.taban")
    assert len(b["digest"]) == 64 and b["members_sample"] and b["can"]["approve"] is False
    assert "dört göz" in b["can"]["approve_blocked"]
    # Hemen karşılaştırma: aynı içerik, özet tutuyor
    same = reader.get(f"/api/v1/baselines/{b['sys_id']}/compare").json()
    assert same["same"] is True and same["verified"] is True and same["origin"] == "history"
    # Sonra: kaynak işletim sistemini değiştirir ve cache'e bağımlılık bildirir, yeni bir sunucu kapsama girer,
    # elle açıklama girilir, onaylı bir değişiklik kaydı işletim sistemi değişikliğini açıklar
    later = e.run("RHEL 9", ["db", "cache"], extra=("yeni",))
    e.owner("""INSERT INTO ingest.manual_edit (ci_sys_id, attributes, requested_by) VALUES (%s, %s, 'dev:ali.duzen')""",
            ids["db"], Jsonb({"short_description": "Bordro veritabanı"}))
    e.store.apply_manual_edits()
    e.owner("""INSERT INTO insight.config_change (ci_sys_id, sys_class_name, attribute, old_value, new_value, data_source,
                                                  observed_at, verdict, evaluated_at, change_number)
               VALUES (%s, 'cmdb_ci_linux_server', 'os', '"RHEL 8"', '"RHEL 9"', 'BMC', now(), 'authorized', now(),
                       'CHG0045678')""", ids["web"])
    d = reader.get(f"/api/v1/baselines/{b['sys_id']}/compare").json()
    assert d["verified"] is True and d["same"] is False
    assert [c["name"] for c in d["added"]] == [f"bsl-{e.tag}-yeni"] and d["removed"] == []
    rows = {(c["name"].rsplit("-", 1)[1], a["attribute"]): a for c in d["changed"] for a in c["attributes"]}
    os_row = rows[("web", "os")]
    assert (os_row["before"], os_row["after"]) == ("RHEL 8", "RHEL 9")
    assert os_row["why"] == {"kind": "authorized", "text": "Onaylı değişiklik CHG0045678"}
    desc = rows[("db", "short_description")]
    assert desc["before"] == "—" and desc["why"]["kind"] == "manual" and "ali.duzen" in desc["why"]["text"]
    assert [(r["parent"]["name"].rsplit("-", 1)[1], r["child"]["name"].rsplit("-", 1)[1])
            for r in d["relations_added"]] == [("web", "cache")]
    assert d["explained"]["authorized"] == 1 and d["counts"]["added"] == 1
    # CSV: aynı sonuç, elektronik tabloya güvenli
    csv_text = reader.get(f"/api/v1/baselines/{b['sys_id']}/compare", params={"format": "csv"}).text
    assert "Onaylı değişiklik CHG0045678" in csv_text and f"bsl-{e.tag}-yeni" in csv_text
    # İkinci taban ve taban ↔ taban: ilk tabanın içeriği yine geçmişten kurulur ve tutar
    b2 = ayse.post("/api/v1/baselines", json={"name": f"Bordro sonrası {e.tag}", "scope": e.scope}, headers=CSRF).json()
    assert b2["member_count"] == 4 and later["yeni"]
    d2 = reader.get(f"/api/v1/baselines/{b['sys_id']}/compare", params={"with": b2["sys_id"]}).json()
    assert d2["verified"] is True and d2["against"]["label"] == f"Bordro sonrası {e.tag}"
    assert d2["counts"] == d["counts"]
    e.conn.close()


def test_four_eyes_retire_and_permissions(ayse, mehmet, reader):
    e = Estate()
    e.run("RHEL 8", ["db"])
    b = ayse.post("/api/v1/baselines", json={"name": f"Onay {e.tag}", "scope": e.scope}, headers=CSRF).json()
    own = ayse.post(f"/api/v1/baselines/{b['sys_id']}/approve", json={}, headers=CSRF)
    assert own.status_code == 409 and own.json()["error"]["code"] == "dort_goz"
    assert reader.post(f"/api/v1/baselines/{b['sys_id']}/approve", json={}, headers=CSRF).status_code == 403
    ok = mehmet.post(f"/api/v1/baselines/{b['sys_id']}/approve", json={"note": "Değişiklik penceresi öncesi"},
                     headers=CSRF)
    assert ok.status_code == 200 and ok.json()["state"] == "approved" and ok.json()["approved_by"] == "dev:mehmet.taban"
    again = mehmet.post(f"/api/v1/baselines/{b['sys_id']}/approve", json={}, headers=CSRF)
    assert again.status_code == 409 and again.json()["error"]["code"] == "durum_uygun_degil"
    # Aynı adla etkin ikinci taban olmaz; okuyucu taban alamaz ama listeyi görür
    dup = ayse.post("/api/v1/baselines", json={"name": f"Onay {e.tag}", "scope": e.scope}, headers=CSRF)
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "ad_kullaniliyor"
    assert reader.post("/api/v1/baselines", json={"name": "Okuyucu", "scope": e.scope}, headers=CSRF).status_code == 403
    listing = reader.get("/api/v1/baselines").json()
    assert any(x["sys_id"] == b["sys_id"] for x in listing["items"]) and listing["can"] == {"create": False,
                                                                                           "approve": False}
    gone = mehmet.post(f"/api/v1/baselines/{b['sys_id']}/retire", json={"reason": "Sistem yeniden kuruldu"},
                       headers=CSRF)
    assert gone.status_code == 200 and gone.json()["state"] == "retired"
    assert all(x["sys_id"] != b["sys_id"] for x in reader.get("/api/v1/baselines").json()["items"])
    # Emeklinin adı yeniden kullanılabilir
    assert ayse.post("/api/v1/baselines", json={"name": f"Onay {e.tag}", "scope": e.scope},
                     headers=CSRF).status_code == 201
    e.conn.close()


def test_scope_errors_and_database_guards(ayse):
    whole = ayse.post("/api/v1/baselines", json={"name": "Her şey", "scope": {"kind": "class", "value": "cmdb_ci"}},
                      headers=CSRF)
    assert whole.status_code == 422 and "Bütün CMDB" in whole.json()["error"]["message"]
    bad = ayse.post("/api/v1/baselines/preview", json={"scope": {"kind": "query", "value": "yok_alan=1"}}, headers=CSRF)
    assert bad.json()["valid"] is False and "Sorgu geçersiz" in bad.json()["problem"]
    svc = ayse.post("/api/v1/baselines/preview", json={"scope": {"kind": "service", "value": "0" * 32}}, headers=CSRF)
    assert svc.json()["valid"] is False and "Hizmet bulunamadı" in svc.json()["problem"]
    empty = ayse.post("/api/v1/baselines", json={"name": "Boş", "scope": {"kind": "query", "value": "nameSTARTSWITHyok-",
                                                                         "class": "cmdb_ci_linux_server"}}, headers=CSRF)
    assert empty.status_code == 422 and empty.json()["error"]["code"] == "kapsam_bos"
    e = Estate()
    e.run("RHEL 8", ["db"])
    b = ayse.post("/api/v1/baselines", json={"name": f"Değişmez {e.tag}", "scope": e.scope}, headers=CSRF).json()
    with psycopg.connect(autocommit=True) as c:
        for query in ("UPDATE gov.baseline SET members = members[1:1], member_count = 1 WHERE sys_id = %s",
                      "UPDATE gov.baseline SET digest = repeat('0', 64) WHERE sys_id = %s",
                      "DELETE FROM gov.baseline WHERE sys_id = %s"):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute(query, (b["sys_id"],))
        with pytest.raises(psycopg.errors.CheckViolation):  # dört göz veritabanında da
            c.execute("UPDATE gov.baseline SET state = 'approved', approved_by = created_by, approved_at = now() "
                      "WHERE sys_id = %s", (b["sys_id"],))
        c.execute("UPDATE gov.baseline SET state = 'retired', retired_by = 'x', retired_at = now() WHERE sys_id = %s",
                  (b["sys_id"],))
        with pytest.raises(psycopg.errors.CheckViolation):  # emekliden geri dönüş yok
            c.execute("UPDATE gov.baseline SET state = 'draft', retired_by = NULL, retired_at = NULL WHERE sys_id = %s",
                      (b["sys_id"],))
    e.conn.close()
    assert datetime.now(UTC) - timedelta(minutes=5) < datetime.fromisoformat(b["taken_at"])


def test_write_outside_history_is_reported_as_unverified(ayse, reader):
    """Değişim geçmişine yazılmadan yapılan değişiklik (ör. veritabanında elle) içeriği geri saramaz: özet tutmaz ve
    karşılaştırma bunu açıkça söyler (verified: false)."""
    e = Estate()
    ids = e.run("RHEL 8", ["db"])
    b = ayse.post("/api/v1/baselines", json={"name": f"Bütünlük {e.tag}", "scope": e.scope}, headers=CSRF).json()
    assert reader.get(f"/api/v1/baselines/{b['sys_id']}/compare").json()["verified"] is True
    e.owner("UPDATE cmdb.cmdb_ci SET short_description = 'geçmişsiz' WHERE sys_id = %s", ids["web"])
    d = reader.get(f"/api/v1/baselines/{b['sys_id']}/compare").json()
    assert d["verified"] is False
    e.conn.close()


def test_compare_uses_the_copy_when_present(ayse, reader):
    """Saklama sınırına yaklaşan tabanın kopyası (görev çalışanı yazar) varsa içerik kopyadan kurulur."""
    from evren_core.baseline import compress, load_current

    e = Estate()
    ids = e.run("RHEL 8", ["db"])
    b = ayse.post("/api/v1/baselines", json={"name": f"Kopyalı {e.tag}", "scope": e.scope}, headers=CSRF).json()
    with psycopg.connect(autocommit=True) as c:
        content, _rows = load_current(c, e.md, list(ids.values()))
        c.execute("UPDATE gov.baseline SET snapshot = %s, snapshot_at = now() WHERE sys_id = %s",
                  (compress(content), b["sys_id"]))
    assert reader.get(f"/api/v1/baselines/{b['sys_id']}").json()["snapshot"] is True
    d = reader.get(f"/api/v1/baselines/{b['sys_id']}/compare").json()
    assert (d["origin"], d["verified"], d["same"]) == ("copy", True, True)
    e.conn.close()
