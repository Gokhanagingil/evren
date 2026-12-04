"""GRC Platformu'na kontrol sonucu ve kanıt teslimi (A1.5, ADR-0061). Görev çalışanı rolüyle, gerçek PostgreSQL ve
GRC Platformu simülatörü (``evren_core.grc.GrcSimulator``; GRC'nin ``record_execution`` ve işlem anahtarı kurallarıyla).

Sınananlar: hazır kontrolün kanıt dosyası + sonucu (iki sistemde aynı SHA-256), sıklık ve "şimdi gönder", tekrar eden
başarısızlıkta GRC bulgusunun tekrar sayısı; kısmi kaynak verisinde ``inconclusive``; yanıtı kaybolan isteğin aynı
işlem anahtarıyla yeniden gönderilip GRC'de tek kayıt kalması; otomatik olmayan GRC kontrolünde kalıcı ret;
kurcalanmış kanıtın gönderilmemesi ve GRC'deki özet uyuşmazlığı; kampanya çalışmasının bir kez gitmesi (örnek ve
istisna sayısıyla); kalite kuralının önemi ve kesin olmayan çalışması; GRC kontrol listesinin önbelleği; yetki
sınırları (görev çalışanı bağı değiştiremez, teslim içeriği değişmez, kanıt salt eklenir). Veriler sentetiktir;
GRC Platformu ile canlı kabul U10."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from evren_core.grc import GrcClient, GrcSimulator, content_sha256
from evren_core.metadata import load_metadata
from evren_governance.grc import GrcExporter

from .conftest import REPO

ROLE = "evren_app_governance"
MD = load_metadata(REPO / "metadata")
CMDB03, KTL_OWNER, KTL_MONITOR, KTL_QUALITY, KTL_CAMPAIGN, KTL_MANUAL = 103, 103, 101, 106, 105, 201


@pytest.fixture
def tx():
    with psycopg.connect() as conn, conn.transaction(force_rollback=True):
        conn.execute("UPDATE gov.grc_link SET state = 'retired'")  # başka testlerin bağları bu testi etkilemesin
        yield conn


@pytest.fixture
def sim():
    return GrcSimulator()


def exporter(sim: GrcSimulator) -> GrcExporter:
    client = GrcClient("https://grc.ornek.test", key=sim.api_key, transport=sim)
    return GrcExporter(MD, client=client, mode="simülatör", public_url="https://evren.ornek.test", simulator=sim)


def as_worker(conn):
    conn.execute(f"SET LOCAL ROLE {ROLE}")


def as_owner(conn):
    conn.execute("RESET ROLE")


def link(conn, control: str, grc_id: int, frequency: str = "daily") -> str:
    return conn.execute("""INSERT INTO gov.grc_link (control, grc_control_id, grc_control_label, frequency, note,
                                                     created_by)
                           VALUES (%s, %s, %s, %s, 'GRC test bağı kuruldu', 'test') RETURNING sys_id""",
                        (control, grc_id, f"KTL-{grc_id}", frequency)).fetchone()[0]


def deliveries(conn, link_id: str) -> list[dict]:
    cur = conn.execute("SELECT * FROM gov.grc_delivery WHERE link = %s ORDER BY id", (link_id,))
    names = [d.name for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def unowned_prod_server(conn) -> str:
    sid = uuid.uuid4().hex
    conn.execute("""INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name, used_for, install_status)
                    VALUES (%s, 'cmdb_ci_linux_server', %s, 'Production', 1)""", (sid, f"000-grc-{sid[:6]}"))
    return sid


def cycle(conn, ex: GrcExporter, totals: dict | None = None) -> dict:
    totals = totals if totals is not None else {}
    as_worker(conn)
    ex.enqueue(conn, totals)
    ex.send(conn, totals)
    as_owner(conn)
    return totals


def test_builtin_control_goes_with_evidence_file_and_matching_hash(tx, sim):
    ci = unowned_prod_server(tx)
    lid = link(tx, "CMDB-03", KTL_OWNER)
    ex = exporter(sim)
    totals = cycle(tx, ex)
    assert totals["grc_enqueued"] == 1 and totals["grc_sent"] == 1
    [d] = deliveries(tx, lid)
    assert d["state"] == "sent" and d["status"] == "fail" and d["trigger"] == "schedule" and d["attempts"] == 1
    [execution] = sim.executions
    assert execution["control_id"] == KTL_OWNER and execution["status"] == "fail" and execution["source"] == "mcp"
    assert execution["exceptions"] >= 1 and execution["sample_size"] >= execution["exceptions"]
    assert "Sahibi olmayan üretim CI'ı" in execution["details"]
    # Kanıt: Evren anlık görüntüsü = GRC'ye yüklenen dosya; iki sistemde aynı SHA-256
    snap = tx.execute("SELECT content, content_sha256, kind FROM insight.evidence_snapshot WHERE sys_id = %s",
                      (d["snapshot"],)).fetchone()
    assert snap[2] == "grc_control" and content_sha256(snap[0]) == snap[1] == d["sha256"]
    [evidence] = sim.evidence.values()
    assert evidence["sha256"] == d["sha256"] == d["grc_evidence_sha256"] and evidence["controls"] == [KTL_OWNER]
    assert execution["evidence_ids"] == [evidence["id"]] and execution["evidence"][0]["sha256"] == d["sha256"]
    assert ci in evidence["content"].decode() and evidence["reference_url"].endswith(f"/api/v1/grc/evidence/{d['snapshot']}")
    prov = execution["provenance"]
    assert prov["control"] == "CMDB-03" and prov["collection_status"] == "complete"
    assert prov["evidence_snapshot"] == {"id": d["snapshot"], "sha256": d["sha256"], "items": execution["exceptions"],
                                         "url": f"https://evren.ornek.test/api/v1/grc/evidence/{d['snapshot']}"}
    assert d["grc_finding_id"] == 1 and sim.findings[1]["recurrence"] == 1
    # Sıklık: günlük bağ aynı gün yeniden gitmez; "şimdi gönder" gider ve GRC'deki açık bulgunun tekrarı artar
    assert cycle(tx, ex).get("grc_enqueued") == 0
    tx.execute("UPDATE gov.grc_link SET send_requested_at = now(), send_requested_by = 'dev:test' WHERE sys_id = %s",
               (lid,))
    assert cycle(tx, ex)["grc_sent"] == 1
    second = deliveries(tx, lid)[-1]
    assert second["trigger"] == "manual" and second["requested_by"] == "dev:test" and second["state"] == "sent"
    assert len(sim.executions) == 2 and sim.findings[1]["recurrence"] == 2 and len(sim.findings) == 1
    assert tx.execute("SELECT send_requested_at FROM gov.grc_link WHERE sys_id = %s", (lid,)).fetchone()[0] is None


def test_partial_source_data_is_sent_only_as_inconclusive(tx, sim):
    """İzleme rolündeki kaynağın son çalışması sağlıksız: CMDB-01 sonucu kesin değildir (GRC de başka sonucu almaz)."""
    tx.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, completed, breaker_state)
                  VALUES (%s, 'Zabbix', 'snapshot', now() + interval '1 minute', true, 'warn')""", (uuid.uuid4(),))
    lid = link(tx, "CMDB-01", KTL_MONITOR)
    cycle(tx, exporter(sim))
    [d] = deliveries(tx, lid)
    assert d["state"] == "sent" and d["status"] == "inconclusive"
    [execution] = sim.executions
    assert execution["status"] == "inconclusive" and execution["provenance"]["collection_status"] == "partial"
    assert execution["provenance"]["depends_on"] == "Zabbix" and "Kesin değil" in execution["details"]
    assert not sim.findings  # kesin olmayan sonuç bulgu açmaz


def test_lost_response_is_retried_with_same_key_and_recorded_once(tx, sim):
    unowned_prod_server(tx)
    lid = link(tx, "CMDB-03", KTL_OWNER)
    ex = exporter(sim)
    sim.lose_next_response = 1  # kanıt dosyası GRC'ye yazıldı ama yanıt kayboldu
    totals = cycle(tx, ex)
    assert totals["grc_retry"] == 1
    [d] = deliveries(tx, lid)
    assert d["state"] == "pending" and d["attempts"] == 1 and d["next_attempt_at"] > datetime.now(UTC)
    assert "ulaşılamadı" in d["last_error"] and len(sim.evidence) == 1
    sim.lose_next_response = 1  # bu kez kontrol sonucunun yanıtı kaybolsun
    for _ in range(2):
        tx.execute("UPDATE gov.grc_delivery SET next_attempt_at = now() - interval '1 second' WHERE link = %s", (lid,))
        cycle(tx, ex)
    [d] = deliveries(tx, lid)
    assert d["state"] == "sent" and d["replayed"] is True and d["attempts"] == 3
    assert len(sim.evidence) == 1 and len(sim.executions) == 1  # GRC'de tek kanıt, tek sonuç
    assert sum(1 for k in sim.seen if k.startswith("evren:ex:")) == 1


def test_non_automatic_grc_control_is_rejected_permanently(tx, sim):
    lid = link(tx, "CMDB-03", KTL_MANUAL)
    ex = exporter(sim)
    assert cycle(tx, ex)["grc_rejected"] == 1
    [d] = deliveries(tx, lid)
    assert d["state"] == "rejected" and "otomatik" in d["last_error"] and not sim.executions
    requests = sim.requests
    cycle(tx, ex)  # reddedilen teslim kendiliğinden yeniden denenmez
    assert sim.requests == requests


def test_tampered_snapshot_is_not_sent_and_grc_hash_mismatch_is_rejected(tx, sim):
    unowned_prod_server(tx)
    lid = link(tx, "CMDB-03", KTL_OWNER)
    ex = exporter(sim)
    as_worker(tx)
    ex.enqueue(tx, {})
    [d] = deliveries(tx, lid)
    # Kanıt salt eklenir: görev çalışanı da değiştiremez
    with pytest.raises(psycopg.Error), tx.transaction():
        tx.execute("UPDATE insight.evidence_snapshot SET note = 'değişti' WHERE sys_id = %s", (d["snapshot"],))
    as_owner(tx)
    # Sahip tetikleyiciyi kapatıp içeriği değiştirirse (veritabanı yöneticisi) teslim gönderilmez
    tx.execute("ALTER TABLE insight.evidence_snapshot DISABLE TRIGGER evidence_snapshot_append_only")
    tx.execute("""UPDATE insight.evidence_snapshot SET content = jsonb_set(content, '{status}', '"pass"')
                  WHERE sys_id = %s""", (d["snapshot"],))
    tx.execute("ALTER TABLE insight.evidence_snapshot ENABLE TRIGGER evidence_snapshot_append_only")
    as_worker(tx)
    ex.send(tx, {})
    as_owner(tx)
    [d] = deliveries(tx, lid)
    assert d["state"] == "rejected" and "kurcalanmış" in d["last_error"] and not sim.evidence
    # GRC'nin döndürdüğü dosya özeti Evren'dekinden farklıysa sonuç gönderilmez
    tx.execute("UPDATE gov.grc_link SET send_requested_at = now() WHERE sys_id = %s", (lid,))
    original = sim._upload

    def bad_upload(data):
        status, payload = original(data)
        return status, {**payload, "sha256": "0" * 64}

    sim._upload = bad_upload  # type: ignore[method-assign]
    cycle(tx, ex)
    d = deliveries(tx, lid)[-1]
    assert d["state"] == "rejected" and "uyuşmuyor" in d["last_error"] and not sim.executions


def test_delivery_content_is_immutable_and_worker_cannot_redefine_link(tx, sim):
    unowned_prod_server(tx)
    lid = link(tx, "CMDB-03", KTL_OWNER)
    cycle(tx, exporter(sim))
    [d] = deliveries(tx, lid)
    as_worker(tx)
    for stmt, args in (("UPDATE gov.grc_link SET grc_control_id = 999 WHERE sys_id = %s", (lid,)),
                       ("UPDATE gov.grc_link SET state = 'paused' WHERE sys_id = %s", (lid,)),
                       ("DELETE FROM gov.grc_delivery WHERE id = %s", (d["id"],))):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
            tx.execute(stmt, args)
    as_owner(tx)
    for stmt in ("UPDATE gov.grc_delivery SET status = 'pass' WHERE id = %s",
                 "UPDATE gov.grc_delivery SET state = 'pending' WHERE id = %s",
                 "DELETE FROM gov.grc_delivery WHERE id = %s"):
        with pytest.raises(psycopg.Error), tx.transaction():
            tx.execute(stmt, (d["id"],))


def _campaign_with_run(conn, *, in_scope: int, outcomes: list[str | None], days_ago: int = 1) -> tuple[str, int]:
    tag = uuid.uuid4().hex[:6]
    cid = conn.execute(
        """INSERT INTO gov.campaign (name, kind, title, scope_class, schedule, due_days, state, created_by)
           VALUES (%s, 'attestation', 'Çeyreklik veri teyidi', 'cmdb_ci_linux_server', '0 9 1 1,4,7,10 *', 20, 'draft',
                   'test') RETURNING sys_id""", (f"GRC kampanya {tag}",)).fetchone()[0]
    started = datetime.now(UTC) - timedelta(days=days_ago)
    run = conn.execute("""INSERT INTO gov.campaign_run (campaign, trigger, started_at, finished_at, status, in_scope,
                                                        created, already_open, unassigned)
                          VALUES (%s, 'manual', %s, %s, 'done', %s, %s, 0, %s) RETURNING id""",
                       (cid, started, started, in_scope, len(outcomes), in_scope - len(outcomes))).fetchone()[0]
    for i, outcome in enumerate(outcomes):
        ci = uuid.uuid4().hex
        conn.execute("INSERT INTO cmdb.cmdb_ci (sys_id, sys_class_name, name) VALUES (%s, 'cmdb_ci_linux_server', %s)",
                     (ci, f"kmp-{tag}-{i}"))
        t = conn.execute(
            """INSERT INTO gov.task (kind, title, description, ci_sys_id, assignee_basis, due_at, source, source_ref,
                                     channel, delivery_status, created_by)
               VALUES ('attestation', 'Teyit', '', %s, 'unassigned', %s, 'campaign', %s, 'evren', 'not_needed', 'test')
               RETURNING sys_id""", (ci, started + timedelta(days=20), cid)).fetchone()[0]
        conn.execute("INSERT INTO gov.task_event (task, actor, action, detail) VALUES (%s, 'test', 'created', %s)",
                     (t, Jsonb({"campaign": "x", "run": run})))
        if outcome:
            conn.execute("UPDATE gov.task SET state = 'done', outcome = %s, closed_at = now() WHERE sys_id = %s",
                         (outcome, t))
    return cid, run


def test_campaign_run_goes_once_with_sample_and_exceptions(tx, sim):
    cid, run = _campaign_with_run(tx, in_scope=4, outcomes=["confirmed", "corrected", "rejected"])
    lid = link(tx, f"campaign:{cid}", KTL_CAMPAIGN, "per_run")
    ex = exporter(sim)
    cycle(tx, ex)
    [d] = deliveries(tx, lid)
    assert d["period"] == f"run:{run}" and d["trigger"] == "run" and d["status"] == "fail"
    [execution] = sim.executions
    # 4 CI kapsamda; 2'si doğrulandı → 2 istisna (reddedilen ve görevi açılamayan)
    assert execution["sample_size"] == 4 and execution["exceptions"] == 2
    assert execution["provenance"]["campaign_run"] == run and execution["provenance"]["period"] == f"run:{run}"
    # Aynı çalışma ikinci kez gitmez (şimdi gönder istense de)
    tx.execute("UPDATE gov.grc_link SET send_requested_at = now() WHERE sys_id = %s", (lid,))
    cycle(tx, ex)
    assert len(deliveries(tx, lid)) == 1 and len(sim.executions) == 1
    assert tx.execute("SELECT send_requested_at FROM gov.grc_link WHERE sys_id = %s", (lid,)).fetchone()[0] is None


def test_campaign_task_cancelled_by_retirement_leaves_the_sample(tx, sim):
    """C1.10: görev süresinde emekliye ayrılan CI'ın iptal edilen görevi istisna sayılmaz, örneklemden düşer."""
    cid, run = _campaign_with_run(tx, in_scope=3, outcomes=["confirmed", None, None], days_ago=30)
    open_cis = [r[0] for r in tx.execute("SELECT ci_sys_id FROM gov.task WHERE source_ref = %s AND state = 'open' "
                                         "ORDER BY ci_sys_id", (cid,)).fetchall()]
    tx.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (open_cis[0],))
    as_worker(tx)
    assert tx.execute("SELECT gov.cancel_retired_campaign_tasks(1000)").fetchone()[0] >= 1
    as_owner(tx)
    lid = link(tx, f"campaign:{cid}", KTL_CAMPAIGN, "per_run")
    cycle(tx, exporter(sim))
    [execution] = sim.executions
    assert execution["sample_size"] == 2 and execution["exceptions"] == 1
    assert execution["provenance"]["campaign_run"] == run
    [d] = deliveries(tx, lid)
    assert d["status"] == "fail"


def test_campaign_run_in_progress_is_not_sent(tx, sim):
    cid, _run = _campaign_with_run(tx, in_scope=2, outcomes=["confirmed", None])  # bir görev açık, süre dolmadı
    lid = link(tx, f"campaign:{cid}", KTL_CAMPAIGN, "per_run")
    cycle(tx, exporter(sim))
    assert deliveries(tx, lid) == [] and not sim.executions


def test_quality_rule_result_carries_severity_and_inconclusive_run(tx, sim):
    rid = tx.execute("""INSERT INTO insight.quality_rule (name, check_kind, scope_class, dimension, severity, task_title,
                                                         created_by)
                        VALUES (%s, 'missing_fields', 'cmdb_ci_linux_server', 'completeness', 'high', 'Eksik alan',
                                'test') RETURNING sys_id""", (f"GRC kural {uuid.uuid4().hex[:6]}",)).fetchone()[0]
    tx.execute("""INSERT INTO insight.quality_rule_run (rule, trigger, finished_at, status, in_scope, matched)
                  VALUES (%s, 'manual', now(), 'done', 5, 2)""", (rid,))
    for _ in range(2):
        tx.execute("INSERT INTO insight.finding (rule, ci_sys_id) VALUES (%s, %s)", (rid, unowned_prod_server(tx)))
    lid = link(tx, f"quality:{rid}", KTL_QUALITY)
    ex = exporter(sim)
    cycle(tx, ex)
    [execution] = sim.executions
    assert (execution["status"], execution["sample_size"], execution["exceptions"], execution["severity"]) == (
        "fail", 5, 2, "high")
    # Son çalışma kesin değilse sonuç da kesin değildir
    tx.execute("""INSERT INTO insight.quality_rule_run (rule, trigger, finished_at, status, in_scope, note)
                  VALUES (%s, 'manual', now() + interval '1 second', 'inconclusive', 0, 'İzleme kaynağı sağlıksız')""",
               (rid,))
    tx.execute("UPDATE gov.grc_link SET send_requested_at = now() WHERE sys_id = %s", (lid,))
    cycle(tx, ex)
    last = sim.executions[-1]
    assert last["status"] == "inconclusive" and last["provenance"]["collection_status"] == "partial"
    assert "severity" not in last and deliveries(tx, lid)[-1]["status"] == "inconclusive"


def test_grc_policy_exceptions_mirror_reopens_lapsed_and_shape_the_control(tx, sim):
    """C1.7 (ADR-0088): GRC makine anahtarına politika istisnalarını açmıyorsa (bugünkü GRC) yansıma boş kalır ve
    nedeni yazılır; açınca yansıma dolar, GRC'de süresi dolan istisnaya dayanan Evren istisnası kalkar (bulgu açılır).
    GRC'ye bağlı kuralda kodsuz istisna sapma sayılır, kodlu istisna kanıtta koduyla ve doğrulamayla gider."""
    from evren_core import controls
    from evren_core.grc import snapshot_content

    tx.execute("DELETE FROM gov.grc_exception")
    tx.execute("UPDATE gov.grc_exception_sync SET synced_at = NULL, items = 0, error = NULL")
    rid = tx.execute("""INSERT INTO insight.quality_rule (name, check_kind, scope_class, dimension, severity, task_title,
                                                         created_by)
                        VALUES (%s, 'missing_fields', 'cmdb_ci_linux_server', 'compliance', 'high', 'Eksik alan',
                                'test') RETURNING sys_id""", (f"GRC istisna {uuid.uuid4().hex[:6]}",)).fetchone()[0]
    tx.execute("""INSERT INTO insight.quality_rule_run (rule, trigger, finished_at, status, in_scope, matched)
                  VALUES (%s, 'manual', now(), 'done', 6, 3)""", (rid,))
    findings = {}
    for key, code in (("approved", "IST-2026-0004"), ("lapsed", "IST-2026-0009"), ("nocode", None)):
        findings[key] = tx.execute(
            """INSERT INTO insight.finding (rule, ci_sys_id, state, exception_until, exception_by, exception_note,
                                            grc_exception)
               VALUES (%s, %s, 'excepted', now() + interval '60 days', 'yonetici', 'Bilinçli kabul', %s)
               RETURNING sys_id""", (rid, unowned_prod_server(tx), code)).fetchone()[0]
    link(tx, f"quality:{rid}", KTL_QUALITY)
    ex = exporter(sim)
    as_worker(tx)
    totals: dict[str, int] = {}
    assert ex.refresh_exceptions(tx, totals, force=True) == 0          # GRC: 403 (kaynakta machine="")
    as_owner(tx)
    sync = tx.execute("SELECT synced_at, error FROM gov.grc_exception_sync").fetchone()
    assert sync[0] is None and "403" in sync[1]
    # Yansıma yokken kodlu istisnanın GRC'de doğrulanıp doğrulanmadığı bilinmez; kodsuz istisna sapmadır
    before = controls.evaluate_quality_rule(tx, MD, rid)
    assert (before.status, before.exceptions) == ("fail", 1)
    assert {g["grc_exception"]: g["grc_verified"] for g in before.extra["exceptions_granted"]} == {
        "IST-2026-0004": None, "IST-2026-0009": None, None: None}

    sim.exceptions_readable = True                                      # GRC'de machine="r" açıldı
    as_worker(tx)
    assert ex.refresh_exceptions(tx, totals, force=True) == 3
    as_owner(tx)
    states = dict(tx.execute("SELECT sys_id, state FROM insight.finding WHERE rule = %s", (rid,)).fetchall())
    assert (states[findings["approved"]], states[findings["lapsed"]], states[findings["nocode"]]) == (
        "excepted", "open", "excepted")
    assert totals["grc_exception_reopened"] >= 1  # başka testlerin kodlu istisnaları da (yansımada yoklar)
    after = controls.evaluate_quality_rule(tx, MD, rid)
    assert (after.status, after.exceptions) == ("fail", 2)              # yeniden açılan + kodsuz istisna
    granted = {g["grc_exception"]: g for g in after.extra["exceptions_granted"]}
    assert granted["IST-2026-0004"]["grc_verified"] is True and granted[None]["grc_verified"] is None
    assert after.provenance["excepted_without_grc"] == 1 and "GRC'de karşılığı olmayan 1 istisna" in after.why
    ci_of = dict(tx.execute("SELECT sys_id, ci_sys_id FROM insight.finding WHERE rule = %s", (rid,)).fetchall())
    states_in_evidence = {e["sys_id"]: e["state"] for e in after.evidence}  # kanıtta CI kimliği
    assert states_in_evidence == {ci_of[findings["lapsed"]]: "open", ci_of[findings["nocode"]]: "excepted_without_grc"}
    content = snapshot_content(after, grc_control_id=KTL_QUALITY, grc_control_label="KTL-0106")
    assert [g["grc_exception"] for g in content["exceptions_granted"]].count("IST-2026-0004") == 1

    # GRC boş liste dönerse önceki yansıma korunur (yanlışlıkla toplu yeniden açma olmaz)
    sim.policy_exceptions.clear()
    as_worker(tx)
    assert ex.refresh_exceptions(tx, totals, force=True) == 0
    as_owner(tx)
    assert tx.execute("SELECT count(*) FROM gov.grc_exception").fetchone()[0] == 3
    assert tx.execute("SELECT state FROM insight.finding WHERE sys_id = %s",
                      (findings["approved"],)).fetchone()[0] == "excepted"


def test_grc_control_list_is_cached_automatic_only(tx, sim):
    tx.execute("DELETE FROM gov.grc_control")  # başka testlerin önbelleği (işlem sonunda geri alınır)
    ex = exporter(sim)
    as_worker(tx)
    assert ex.refresh_controls(tx, force=True) == 6
    as_owner(tx)
    rows = dict(tx.execute("SELECT id, present FROM gov.grc_control WHERE id BETWEEN 101 AND 299").fetchall())
    assert set(rows) == {101, 102, 103, 104, 105, 106} and all(rows.values())  # elle kontrol (201) listede yok
    sim.controls[106]["active"] = 0
    as_worker(tx)
    ex.refresh_controls(tx, force=True)
    as_owner(tx)
    assert tx.execute("SELECT present FROM gov.grc_control WHERE id = 106").fetchone()[0] is False


def test_wrong_machine_key_is_retried_not_rejected(tx, sim):
    unowned_prod_server(tx)
    lid = link(tx, "CMDB-03", KTL_OWNER)
    client = GrcClient("https://grc.ornek.test", key="yanlis-anahtar-" + "x" * 30, transport=sim)
    ex = GrcExporter(MD, client=client, mode="açık", public_url=None)
    cycle(tx, ex)
    [d] = deliveries(tx, lid)
    assert d["state"] == "pending" and "anahtar" in d["last_error"] and not sim.evidence
    assert "yanlis" not in d["last_error"]  # anahtar hata iletisine yazılmaz



def test_concurrent_evaluation_does_not_double_a_send_now_request(sim):
    """İki değerlendirme aynı anda çalışsa (tek etkin örnek kilidi dışında) şimdi gönder isteği tek teslim açar: bağ
    satırı kilitlenir ve yeniden okunur; başka oturumun tuttuğu bağ atlanır. Bağ işlenir (commit), test sonunda emekliye
    ayrılır; gönderilmiş teslim silinemez (tasarım gereği) ve test veritabanında kalır."""
    with psycopg.connect(autocommit=True) as o:
        o.execute("UPDATE gov.grc_link SET state = 'retired' WHERE control = 'CMDB-03' AND state <> 'retired'")
        lid = o.execute("""INSERT INTO gov.grc_link (control, grc_control_id, frequency, note, created_by,
                                                     send_requested_at, send_requested_by, last_sent_at)
                           VALUES ('CMDB-03', 9103, 'monthly', 'Eşzamanlılık testi bağı', 'test', now(), 'dev:test', now())
                           RETURNING sys_id""").fetchone()[0]
        sim.controls[9103] = {**sim.controls[103], "id": 9103}
        try:
            with psycopg.connect(autocommit=True) as holder, psycopg.connect(autocommit=True) as worker:
                worker.execute(f"SET ROLE {ROLE}")
                holder.execute("BEGIN")
                holder.execute("SELECT 1 FROM gov.grc_link WHERE sys_id = %s FOR UPDATE", (lid,))  # ilk tur sürüyor
                ex = exporter(sim)
                assert ex.enqueue(worker, {}) == 0  # kilitli bağ atlandı: ikinci teslim yok
                holder.execute("ROLLBACK")
                assert ex.enqueue(worker, {}) == 1
                assert ex.enqueue(worker, {}) == 0  # istek karşılandı (aylık bağ, yeni gönderilmiş)
                ex.send(worker, {})
            assert o.execute("SELECT count(*), min(state) FROM gov.grc_delivery WHERE link = %s",
                             (lid,)).fetchone() == (1, "sent")
        finally:
            o.execute("UPDATE gov.grc_link SET state = 'retired' WHERE sys_id = %s", (lid,))


def test_grc_ai_systems_mirror_feeds_the_ai_gate_and_survives_bad_reads(tx, sim):
    """G1 (ADR-0107): GRC yapay zekâ envanterini makine anahtarına açmıyorsa (bugünkü GRC) yansıma boş kalır, neden
    yazılır ve kapı yerel değerlendirmeye bakar. Açınca yansıma dolar, kapı GRC kaydına bakar; GRC boş liste dönerse
    önceki yansıma korunur; yansıma yedi günden eskiyse kapı yine yerel değerlendirmeye döner. YZ-01 de aynı kapıyı
    kullanır."""
    import copy
    import dataclasses
    from datetime import date

    from evren_core import controls
    from evren_core.ai_governance import gate, load_ai_governance, with_grc

    tx.execute("DELETE FROM gov.grc_ai_system")
    tx.execute("UPDATE gov.grc_ai_sync SET synced_at = NULL, items = 0, error = NULL, tried_at = NULL")
    doc = copy.deepcopy(MD.ai_governance)
    doc["uses"]["kurum-asistani"]["grc_system"] = "YZS-0003"
    doc["uses"]["eslesme-aciklama"]["grc_system"] = "YZS-0007"   # GRC'de fikir aşamasında, sınıflandırılmamış
    pol = load_ai_governance(doc)
    today = date(2026, 12, 4)
    ex = exporter(sim)
    as_worker(tx)
    assert ex.refresh_ai_systems(tx, force=True) == 0                 # GRC: 403 (kaynakta machine="")
    as_owner(tx)
    sync = tx.execute("SELECT synced_at, error FROM gov.grc_ai_sync").fetchone()
    assert sync[0] is None and "403" in sync[1]
    fb = with_grc(pol, tx)
    assert fb.grc is None and "403" in fb.grc_note
    assert gate(fb, "kurum-asistani", model="kurum-llm", today=today).source == "local_fallback"

    sim.ai_readable = True                                            # GRC'de machine="r" açıldı
    as_worker(tx)
    assert ex.refresh_ai_systems(tx, force=True) == 3
    as_owner(tx)
    live = with_grc(pol, tx)
    ok = gate(live, "kurum-asistani", model="kurum-llm", today=today)
    assert ok.allowed and ok.source == "grc"
    no = gate(live, "eslesme-aciklama", model="kurum-llm", today=today)
    assert not no.allowed and {"grc_siniflandirilmadi", "grc_yasam_dongusu"} <= set(no.codes)
    yz01 = controls.evaluate_builtin(tx, dataclasses.replace(MD, ai_governance=doc), "YZ-01")
    assert yz01.status == "fail" and [e["sys_id"] for e in yz01.evidence] == ["eslesme-aciklama"]

    # GRC boş liste dönerse önceki yansıma korunur
    sim.ai_systems.clear()
    as_worker(tx)
    assert ex.refresh_ai_systems(tx, force=True) == 0
    as_owner(tx)
    assert tx.execute("SELECT count(*) FROM gov.grc_ai_system").fetchone()[0] == 3
    assert "boş" in tx.execute("SELECT error FROM gov.grc_ai_sync").fetchone()[0]
    # Yedi günden eski yansımaya güvenilmez
    tx.execute("UPDATE gov.grc_ai_sync SET synced_at = now() - interval '8 days'")
    stale = with_grc(pol, tx)
    assert stale.grc is None and "7 günden" in stale.grc_note
    # API rolü yansımayı okur, yazamaz
    tx.execute("SET LOCAL ROLE evren_app_api")
    assert tx.execute("SELECT count(*) FROM gov.grc_ai_system").fetchone()[0] == 3
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
        tx.execute("UPDATE gov.grc_ai_system SET risk_class = 'minimal'")
    as_owner(tx)
