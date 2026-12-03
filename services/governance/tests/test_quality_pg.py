"""Kural değerlendirme (U8.6, ADR-0037): ilişkisiz veritabanı → bulgu → sorumluya tek görev; düzeltilince bulgu ve
görev kendiliğinden kapanır; "geçerli değil" süreli istisna; "reddedildi" sorumlu değişene kadar yeni görev açmaz;
boş alan ayrıntısı; kaynak rolü sağlıksızken sonuç yok; izinli olmayan ilişki; sınır; sağlık ölçümü; en az yetki.
Veriler sentetiktir."""
from __future__ import annotations

import secrets
import uuid
from datetime import timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from evren_core.governance import ServiceNowTaskSimulator
from evren_governance import GovernanceConfig, GovernanceWorker
from evren_governance.quality import measure_health, snapshot_health


def owner() -> psycopg.Connection:
    return psycopg.connect(autocommit=True)


def person() -> str:
    sid = uuid.uuid4().hex
    with owner() as c:
        c.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, source) VALUES (%s, %s, %s, 'evren')",
                  (sid, f"kural.{sid[:8]}", f"Kural Kişi {sid[:6]}"))
    return sid


def ci(name: str, cls: str, *, owned_by: str | None = None, used_for: str | None = None) -> str:
    with owner() as c:
        return c.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, owned_by, used_for) VALUES (%s, %s, %s, %s)
                            RETURNING sys_id""", (cls, name, owned_by, used_for)).fetchone()[0]


def relate(parent: str, child: str, rel_type: str = "Runs on::Runs") -> None:
    with owner() as c:
        c.execute("""INSERT INTO cmdb.cmdb_rel_ci (parent, child, type)
                     SELECT %s, %s, sys_id FROM cmdb.cmdb_rel_type WHERE name = %s""", (parent, child, rel_type))


def rule(tag: str, kind: str, params: dict, *, scope_class: str, query: str | None = None, max_findings: int = 100,
         open_task: bool = True, dimension: str = "completeness") -> str:
    with owner() as c:
        return c.execute(
            """INSERT INTO insight.quality_rule (name, description, check_kind, params, scope_class, scope_query, dimension,
                                                 severity, open_task, task_title, task_instructions, due_days, channel,
                                                 exception_days, max_findings, state, next_run_at, created_by)
               VALUES (%s, 'Test kuralı', %s, %s, %s, %s, %s, 'medium', %s, 'İlişkileri tamamlayın',
                       'Kullanan uygulamayı ekleyin.', 14, 'evren', 30, %s, 'active', now() - interval '1 minute',
                       'test:kurulum') RETURNING sys_id""",
            (f"Kural {tag} {kind}", kind, Jsonb(params), scope_class,
             query if query is not None else f"nameSTARTSWITH{tag}", dimension, open_task, max_findings)).fetchone()[0]


def request_run(rid: str) -> None:
    with owner() as c:
        c.execute("INSERT INTO insight.quality_rule_run (rule, trigger, requested_by, status) "
                  "VALUES (%s, 'manual', 'test', 'requested')", (rid,))


def findings(rid: str) -> list[dict]:
    with owner() as c:
        cur = c.execute("""SELECT f.*, c.name AS ci_name FROM insight.finding f JOIN cmdb.cmdb_ci c ON c.sys_id = f.ci_sys_id
                            WHERE f.rule = %s ORDER BY c.name, f.first_seen_at""", (rid,))
        names = [d.name for d in cur.description]
        return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def tasks(finding: str) -> list[dict]:
    with owner() as c:
        cur = c.execute("SELECT * FROM gov.task WHERE source = 'rule' AND source_ref = %s ORDER BY created_at", (finding,))
        names = [d.name for d in cur.description]
        return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def last_run(rid: str) -> dict:
    with owner() as c:
        cur = c.execute("SELECT * FROM insight.quality_rule_run WHERE rule = %s ORDER BY id DESC LIMIT 1", (rid,))
        return dict(zip([d.name for d in cur.description], cur.fetchone(), strict=True))


def decide(task_id: str, outcome: str, note: str = "Bilinçli olarak bağımsız çalışıyor") -> None:
    """API'nin yaptığı gibi (karar API'dedir; burada sahibiyle kurulum)."""
    with owner() as c:
        c.execute("""UPDATE gov.task SET state = 'done', outcome = %s, outcome_note = %s, closed_by = 'dev:sorumlu',
                            closed_at = now() WHERE sys_id = %s""", (outcome, note, task_id))


@pytest.fixture
def worker():
    cfg = GovernanceConfig(conninfo="", public_url="https://evren.ornek.test", worker_id=f"test-kural-{uuid.uuid4().hex[:6]}",
                           sync_minutes=1)
    return GovernanceWorker(cfg, transport=ServiceNowTaskSimulator(), connect=lambda: psycopg.connect())


@pytest.fixture(autouse=True)
def _only_this_tests_rules():
    """Önceki sınamaların kuralları duraklatılır: kaynak çalışması tetiği (P1.3) her sağlıklı çalışmada role bağlı bütün
    etkin kuralları değerlendirir; sınama yalnız kendi kuralını görsün."""
    with owner() as c:
        c.execute("UPDATE insight.quality_rule SET state = 'paused' WHERE state = 'active'")
        c.execute("UPDATE insight.quality_rule_run SET status = 'failed', finished_at = now(), note = 'Sınama yalıtımı' "
                  "WHERE status IN ('requested', 'running')")


def cycle(worker: GovernanceWorker) -> dict:
    with worker.open() as conn:
        return worker.cycle(conn)


ORPHAN_DB = {"related_classes": ["cmdb_ci_appl", "cmdb_ci_computer", "cmdb_ci_business_app", "cmdb_ci_service"],
             "exclude_classes": ["cmdb_ci_db_instance"]}


def test_orphan_database_opens_one_task_and_closes_when_fixed(worker):
    tag = f"kdb{uuid.uuid4().hex[:6]}"
    sahip = person()
    used = ci(f"{tag}-a-kullanilan", "cmdb_ci_db_mssql_instance", owned_by=sahip)
    relate(ci(f"{tag}-uygulama", "cmdb_ci_appl"), used, "Depends on::Used by")
    lonely = ci(f"{tag}-b-yalniz", "cmdb_ci_db_ora_instance", owned_by=sahip)
    orphan = ci(f"{tag}-c-sahipsiz", "cmdb_ci_db_instance")
    other_db = ci(f"{tag}-d-replika", "cmdb_ci_db_instance", owned_by=sahip)
    relate(other_db, orphan, "Depends on::Used by")  # veritabanı ↔ veritabanı ilişkisi sayılmaz
    rid = rule(tag, "no_relation", ORPHAN_DB, scope_class="cmdb_ci_db_instance")
    totals = cycle(worker)
    run = last_run(rid)
    assert run["status"] == "done" and run["in_scope"] == 4 and run["matched"] == 3 and run["tasks_opened"] == 3
    assert totals["health_measured"] == 1
    fs = {f["ci_sys_id"]: f for f in findings(rid)}
    assert set(fs) == {lonely, orphan, other_db} and all(f["state"] == "open" for f in fs.values())
    assert "ilişkisi yok" in fs[lonely]["details"]["text"]
    t = tasks(fs[lonely]["sys_id"])
    assert len(t) == 1 and t[0]["assignee_user"] == sahip and t[0]["kind"] == "finding"
    assert t[0]["title"].endswith(f"{tag}-b-yalniz") and "Bulgu:" in t[0]["description"]
    assert tasks(fs[orphan]["sys_id"])[0]["assignee_basis"] == "unassigned"
    # İkinci çalışma: aynı bulgu ve görev, yenisi yok
    request_run(rid)
    cycle(worker)
    assert last_run(rid)["opened"] == 0 and last_run(rid)["tasks_opened"] == 0 and len(findings(rid)) == 3
    # Sorumlu ilişkiyi kurar → bulgu kapanır, görev "Bulgu giderildi" ile kapanır
    relate(lonely, ci(f"{tag}-sunucu", "cmdb_ci_linux_server"))
    request_run(rid)
    cycle(worker)
    assert last_run(rid)["resolved"] == 1
    f = next(x for x in findings(rid) if x["ci_sys_id"] == lonely)
    assert f["state"] == "resolved" and f["resolved_at"] is not None
    closed = tasks(f["sys_id"])[0]
    assert closed["state"] == "done" and closed["outcome"] == "resolved" and closed["closed_by"] == "evren:kural"


def test_not_applicable_is_a_timed_exception_and_rejection_waits_for_new_owner(worker):
    tag = f"kis{uuid.uuid4().hex[:6]}"
    ilk, sonraki = person(), person()
    a = ci(f"{tag}-a", "cmdb_ci_db_instance", owned_by=ilk)
    b = ci(f"{tag}-b", "cmdb_ci_db_instance", owned_by=ilk)
    rid = rule(tag, "no_relation", ORPHAN_DB, scope_class="cmdb_ci_db_instance")
    cycle(worker)
    fa, fb = (next(f for f in findings(rid) if f["ci_sys_id"] == x) for x in (a, b))
    decide(tasks(fa["sys_id"])[0]["sys_id"], "not_applicable")
    decide(tasks(fb["sys_id"])[0]["sys_id"], "rejected", "Bu veritabanının sorumlusu ben değilim")
    fa2, fb2 = (next(f for f in findings(rid) if f["ci_sys_id"] == x) for x in (a, b))
    assert fa2["state"] == "excepted" and fa2["exception_by"] == "dev:sorumlu" and fa2["exception_until"] is not None
    assert fb2["state"] == "open" and fb2["triage"] is True
    request_run(rid)
    cycle(worker)
    assert len(tasks(fa["sys_id"])) == 1 and len(tasks(fb["sys_id"])) == 1  # istisna ve ayıklama: yeni görev yok
    # Sorumlu değişince ayıklanan bulgu yeni sorumluya gider
    with owner() as c:
        c.execute("UPDATE cmdb.cmdb_ci SET owned_by = %s WHERE sys_id = %s", (sonraki, b))
        c.execute("UPDATE insight.finding SET exception_until = now() - interval '1 minute' WHERE sys_id = %s",
                  (fa["sys_id"],))
    request_run(rid)
    cycle(worker)
    tb = tasks(fb["sys_id"])
    assert len(tb) == 2 and tb[1]["assignee_user"] == sonraki
    assert next(f for f in findings(rid) if f["ci_sys_id"] == b)["triage"] is False
    # Süresi dolan istisna yeniden açılır ve yeni görev alır
    assert next(f for f in findings(rid) if f["ci_sys_id"] == a)["state"] == "open"
    assert len(tasks(fa["sys_id"])) == 2


def test_missing_fields_details_and_no_task_rule(worker):
    tag = f"kmf{uuid.uuid4().hex[:6]}"
    ci(f"{tag}-dolu", "cmdb_ci_linux_server", owned_by=person(), used_for="Production")
    bos = ci(f"{tag}-bos", "cmdb_ci_linux_server", used_for="Production")
    ci(f"{tag}-test", "cmdb_ci_linux_server", used_for="Test")
    rid = rule(tag, "missing_fields", {"fields": ["owned_by"]}, scope_class="cmdb_ci",
               query=f"nameSTARTSWITH{tag}^used_for=Production", open_task=False, dimension="compliance")
    cycle(worker)
    (f,) = findings(rid)
    assert f["ci_sys_id"] == bos and f["details"]["empty"] == ["owned_by"] and f["details"]["text"] == "Boş alan: Sahibi"
    assert tasks(f["sys_id"]) == [] and last_run(rid)["in_scope"] == 2


def test_role_rule_is_inconclusive_when_role_sources_are_not_healthy(worker):
    tag = f"krl{uuid.uuid4().hex[:6]}"
    ci(f"{tag}-srv", "cmdb_ci_linux_server", used_for="Production")
    with owner() as c:  # izleme kaynaklarının son çalışması tamamlanmamış
        for (src,) in c.execute("SELECT name FROM ingest.data_source WHERE role = 'Monitoring'").fetchall():
            c.execute("INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, completed) "
                      "VALUES (gen_random_uuid(), %s, 'snapshot', now(), false)",
                      (src,))
    rid = rule(tag, "not_seen_by_role", {"role": "Monitoring"}, scope_class="cmdb_ci_server", dimension="coverage")
    cycle(worker)
    run = last_run(rid)
    assert run["status"] == "inconclusive" and "sağlıklı değil" in run["note"] and findings(rid) == []


def test_relation_not_allowed_reports_offending_relations(worker):
    tag = f"kri{uuid.uuid4().hex[:6]}"
    srv = ci(f"{tag}-srv", "cmdb_ci_linux_server")
    app = ci(f"{tag}-app", "cmdb_ci_appl")
    relate(srv, app)  # sunucu "Runs on" uygulama: yön ters
    relate(app, ci(f"{tag}-srv2", "cmdb_ci_linux_server"))  # izinli
    rid = rule(tag, "relation_not_allowed", {}, scope_class="cmdb_ci", open_task=False, dimension="correctness")
    cycle(worker)
    (f,) = findings(rid)
    assert f["ci_sys_id"] == srv and f["details"]["relations"][0]["verdict"] == "reversed"
    assert "yön ters" in f["details"]["text"]


def test_limit_and_invalid_rule_fail_without_touching_findings(worker):
    tag = f"klm{uuid.uuid4().hex[:6]}"
    for i in range(3):
        ci(f"{tag}-{i}", "cmdb_ci_db_instance")
    rid = rule(tag, "no_relation", ORPHAN_DB, scope_class="cmdb_ci_db_instance", max_findings=2)
    bad = rule(tag, "missing_fields", {"fields": ["olmayan_alan"]}, scope_class="cmdb_ci")
    cycle(worker)
    assert last_run(rid)["status"] == "failed" and "sınırı" in last_run(rid)["note"] and findings(rid) == []
    assert last_run(bad)["status"] == "failed" and "olmayan_alan" in last_run(bad)["note"]


def test_health_measures_dimensions_and_includes_rules(worker):
    tag = f"khs{uuid.uuid4().hex[:6]}"
    ci(f"{tag}-db", "cmdb_ci_db_instance")
    rid = rule(tag, "no_relation", ORPHAN_DB, scope_class="cmdb_ci_db_instance")
    cycle(worker)
    with worker.open() as conn:
        h = measure_health(conn, worker.metadata)
        assert snapshot_health(conn, worker.metadata, force=True) is True
        assert snapshot_health(conn, worker.metadata) is False  # bir saat dolmadan yeniden ölçmez
    assert set(h["dimensions"]) == {"completeness", "correctness", "compliance", "coverage"}
    metric = next(m for m in h["dimensions"]["completeness"]["metrics"] if m["id"] == f"rule:{rid}")
    assert metric["open"] == 1 and metric["total"] == 1 and metric["pct"] == 0.0
    assert h["overall"] is not None and h["grade"] in ("good", "warn", "bad")


def test_worker_cannot_except_define_or_decide(worker):
    tag = f"kyt{uuid.uuid4().hex[:6]}"
    ci(f"{tag}-db", "cmdb_ci_db_instance")
    rid = rule(tag, "no_relation", ORPHAN_DB, scope_class="cmdb_ci_db_instance")
    cycle(worker)
    (f,) = findings(rid)
    with owner() as c:
        c.execute("SET ROLE evren_app_governance")
        for stmt, args in (("UPDATE insight.finding SET exception_until = now() + interval '1 day' WHERE sys_id = %s",
                            (f["sys_id"],)),
                           ("UPDATE insight.quality_rule SET state = 'paused' WHERE sys_id = %s", (rid,)),
                           ("DELETE FROM insight.finding WHERE sys_id = %s", (f["sys_id"],))):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(stmt, args)
        with pytest.raises(psycopg.errors.CheckViolation):  # istisnasız "istisna" durumu olmaz
            c.execute("UPDATE insight.finding SET state = 'excepted' WHERE sys_id = %s", (f["sys_id"],))
    with owner() as c:  # kapanan bulgu yeniden açılmaz
        c.execute("UPDATE insight.finding SET state = 'resolved', resolved_at = now() WHERE sys_id = %s", (f["sys_id"],))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("UPDATE insight.finding SET state = 'open' WHERE sys_id = %s", (f["sys_id"],))


# ------------------------------------------------------------------ kapsam boşluğu (P1.1, ADR-0046)
COVERAGE = {"roles": ["Monitoring", "EndpointSecurity"], "fresh_days": 7,
            "observed_by": ["Virtualization", "Discovery"], "observed_within_hours": 48}


def healthy_runs(*roles: str) -> None:
    """Rollerin kaynaklarına sağlıklı son çalışma (devre kesici OK); kural sonuç verebilsin."""
    with owner() as c:
        for (src,) in c.execute("SELECT name FROM ingest.data_source WHERE role = ANY(%s)", (list(roles),)).fetchall():
            c.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at, completed,
                                                         breaker_state)
                         VALUES (gen_random_uuid(), %s, 'snapshot', clock_timestamp(), clock_timestamp(), true, 'ok')""",
                      (src,))


def seen(ci_id: str, source: str, days_ago: float, run: str | None = None) -> None:
    """CI'ın ``source`` tarafından ``days_ago`` gün önce (``run`` çalışmasında) görülmesi (kaynak kaydı + etkin bağ)."""
    key = f"{source}-{ci_id[:12]}"
    with owner() as c:
        c.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen,
                                                        last_run)
                     VALUES (%s, %s, 'cmdb_ci_linux_server', 'x', now() - make_interval(secs => %s), %s)
                     ON CONFLICT (data_source, source_key) DO UPDATE SET last_seen = EXCLUDED.last_seen,
                                                                       last_run = EXCLUDED.last_run""",
                  (source, key, days_ago * 86400, run))
        c.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by)
                     VALUES (%s, %s, %s, 'rule', 'test') ON CONFLICT DO NOTHING""", (source, key, ci_id))


def test_coverage_gap_collects_missing_roles_in_one_finding_and_closes_when_covered(worker):
    tag = f"kps{uuid.uuid4().hex[:6]}"
    sahip = person()
    srv = ci(f"{tag}-calisan", "cmdb_ci_linux_server", owned_by=sahip, used_for="Production")
    kapali = ci(f"{tag}-kapali", "cmdb_ci_linux_server", owned_by=sahip, used_for="Production")
    seen(srv, "vCenter", 0.1)            # çalışıyor (sanallaştırma 2,4 saat önce gördü)
    seen(srv, "Zabbix", 14)              # izleme 14 gündür görmüyor
    seen(kapali, "vCenter", 10)          # 10 gündür hiçbir gözlemci görmüyor: kapatılmış, görev açılmaz
    healthy_runs("Monitoring", "EndpointSecurity", "Virtualization", "Discovery")
    rid = rule(tag, "coverage_gap", COVERAGE, scope_class="cmdb_ci_server", query=f"nameSTARTSWITH{tag}",
               dimension="coverage")
    cycle(worker)
    run = last_run(rid)
    assert run["status"] == "done", run["note"]
    [f] = findings(rid)
    assert f["ci_name"] == f"{tag}-calisan" and f["details"]["missing"] == ["Monitoring", "EndpointSecurity"]
    assert f["details"]["last_seen"]["EndpointSecurity"] is None and f["details"]["last_seen"]["Monitoring"]
    assert f["details"]["text"] == "İzleme rolünde 14 gündür görülmüyor; Uç nokta güvenliği rolünde hiç görülmedi"
    [t] = tasks(f["sys_id"])
    assert t["state"] == "open" and "14 gündür" in t["description"]
    # İzleme giderildi: bulgu aynı kalır, yalnızca uç nokta güvenliği eksik; görev açık
    seen(srv, "Zabbix", 0)
    healthy_runs("Monitoring", "EndpointSecurity", "Virtualization", "Discovery")
    request_run(rid)
    cycle(worker)
    [f2] = findings(rid)
    assert f2["sys_id"] == f["sys_id"] and f2["state"] == "open" and f2["details"]["missing"] == ["EndpointSecurity"]
    assert tasks(f["sys_id"])[0]["state"] == "open" and len(tasks(f["sys_id"])) == 1
    # P1.3: giderilen rol kanıtıyla kaydedilir (bulgu açıkken)
    [rec] = f2["details"]["recovered"]
    assert rec["role"] == "Monitoring" and rec["data_source"] == "Zabbix" and rec["at"]
    assert "İzleme rolü giderildi (Zabbix gördü" in f2["details"]["text"]
    # Uç nokta güvenliği de gördü: bulgu kapanır, görev kendiliğinden kapanır
    seen(srv, "Defender", 0)
    healthy_runs("Monitoring", "EndpointSecurity", "Virtualization", "Discovery")
    request_run(rid)
    cycle(worker)
    [f3] = findings(rid)
    assert f3["state"] == "resolved"
    assert tasks(f["sys_id"])[0]["state"] != "open"
    closure = f3["details"]["closure"]  # kapanış notu bulgu boyunca giderilen bütün rolleri sayar
    assert closure["reason"] == "fixed" and [e["role"] for e in closure["seen"]] == ["Monitoring", "EndpointSecurity"]


def test_coverage_gap_is_inconclusive_when_an_observer_role_is_unhealthy(worker):
    tag = f"kpi{uuid.uuid4().hex[:6]}"
    srv = ci(f"{tag}-srv", "cmdb_ci_linux_server", used_for="Production")
    seen(srv, "vCenter", 0.1)
    healthy_runs("Monitoring", "EndpointSecurity", "Discovery")
    with owner() as c:  # sanallaştırma kaynağının son çalışması tamamlanmamış
        for (src,) in c.execute("SELECT name FROM ingest.data_source WHERE role = 'Virtualization'").fetchall():
            c.execute("INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, completed) "
                      "VALUES (gen_random_uuid(), %s, 'snapshot', clock_timestamp(), false)", (src,))
    rid = rule(tag, "coverage_gap", COVERAGE, scope_class="cmdb_ci_server", dimension="coverage")
    cycle(worker)
    assert last_run(rid)["status"] == "inconclusive" and findings(rid) == []


def queue_item(source: str, key: str, candidate: str, probability: float = 0.99) -> str:
    """Kaynağın eşleşmemiş kaydı kuyrukta; aday olarak ``candidate`` CI'ını gösteriyor."""
    with owner() as c:
        c.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen)
                     VALUES (%s, %s, 'cmdb_ci_linux_server', 'x', now())""", (source, key))
        return c.execute("""INSERT INTO ingest.match_candidate (data_source, source_key, reason, candidates)
                            VALUES (%s, %s, 'Kural 2 CI ile eşleşti', %s) RETURNING sys_id""",
                         (source, key, Jsonb([{"sys_id": candidate, "probability": probability}]))).fetchone()[0]


def test_identity_gap_opens_no_owner_task_and_closes_when_the_queue_links_the_record(worker):
    """P1.2: izleme sunucuyu tanıyor ama kaydı kuyrukta bekliyor → sahibine görev yok; kuyruk bağlayınca bulgu kapanır."""
    tag = f"kik{uuid.uuid4().hex[:6]}"
    srv = ci(f"{tag}-srv", "cmdb_ci_linux_server", owned_by=person(), used_for="Production")
    seen(srv, "vCenter", 0.1)
    qid = queue_item("Zabbix", f"{tag}-zbx", srv)
    healthy_runs("Monitoring", "Virtualization", "Discovery")
    rid = rule(tag, "coverage_gap", {"roles": ["Monitoring"], "observed_by": ["Virtualization", "Discovery"]},
               scope_class="cmdb_ci_server", dimension="coverage")
    cycle(worker)
    [f] = findings(rid)
    d = f["details"]
    assert d["identity_only"] is True and d["identity"][0]["kind"] == "queue" and d["identity"][0]["candidate"] == qid
    assert "eşleştirme kuyruğunda" in d["text"] and tasks(f["sys_id"]) == []
    with owner() as c:  # eşleştirme analisti kaydı sunucuya bağladı
        c.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by)
                     VALUES ('Zabbix', %s, %s, 'manual', 'analist')""", (f"{tag}-zbx", srv))
        c.execute("UPDATE ingest.match_candidate SET status = 'accepted', decided_by = 'analist', decided_at = now() "
                  "WHERE sys_id = %s", (qid,))
    healthy_runs("Monitoring", "Virtualization", "Discovery")
    request_run(rid)
    cycle(worker)
    assert findings(rid)[0]["state"] == "resolved" and tasks(f["sys_id"]) == []


def test_mixed_gap_opens_owner_task_and_duplicate_is_a_hint(worker):
    """İzleme için kuyruk ipucu, uç nokta güvenliği gerçekten eksik → sahibine görev (metinde kimlik notu); başka bir
    örnekte aynı adlı, izleme kaynağına bağlı ikinci CI olası mükerrer ipucudur."""
    tag = f"kim{uuid.uuid4().hex[:6]}"
    srv = ci(f"{tag}-srv", "cmdb_ci_linux_server", owned_by=person(), used_for="Production")
    seen(srv, "vCenter", 0.1)
    queue_item("Zabbix", f"{tag}-zbx", srv)
    dup_src = ci(f"{tag}-dup", "cmdb_ci_linux_server", owned_by=person(), used_for="Production")
    seen(dup_src, "vCenter", 0.1)
    twin = ci(f"{tag}-dup.corp.local", "cmdb_ci_linux_server")  # aynı kısa ad; izleme kaynağı buna bağlanmış
    seen(twin, "Zabbix", 0)
    healthy_runs("Monitoring", "EndpointSecurity", "Virtualization", "Discovery")
    rid = rule(tag, "coverage_gap", COVERAGE, scope_class="cmdb_ci_server", dimension="coverage")
    cycle(worker)
    by_ci = {f["ci_name"]: f for f in findings(rid)}
    mixed = by_ci[f"{tag}-srv"]["details"]
    assert mixed["identity_only"] is False and mixed["identity_roles"] == ["Monitoring"]
    [t] = tasks(by_ci[f"{tag}-srv"]["sys_id"])
    assert "olası kimlik boşluğu" in t["description"]
    dup = by_ci[f"{tag}-dup"]["details"]
    assert [h["kind"] for h in dup["identity"]] == ["duplicate"] and dup["identity"][0]["ci"] == twin
    assert dup["identity_roles"] == ["Monitoring"] and dup["identity_only"] is False  # uç nokta yine eksik
    assert f"{tag}-dup.corp.local" in by_ci[f"{tag}-dup"]["details"]["text"]


def test_weak_queue_candidate_is_not_an_identity_hint(worker):
    """Yalnızca IP'ye dayanan %12'lik aday kimlik ipucu sayılmaz: gerçek kapsam boşluğu sahibine görev olarak gider."""
    tag = f"kiw{uuid.uuid4().hex[:6]}"
    srv = ci(f"{tag}-srv", "cmdb_ci_linux_server", owned_by=person(), used_for="Production")
    seen(srv, "vCenter", 0.1)
    queue_item("Zabbix", f"{tag}-zbx", srv, probability=0.12)
    healthy_runs("Monitoring", "Virtualization", "Discovery")
    rid = rule(tag, "coverage_gap", {"roles": ["Monitoring"], "observed_by": ["Virtualization", "Discovery"]},
               scope_class="cmdb_ci_server", dimension="coverage")
    cycle(worker)
    [f] = findings(rid)
    assert f["details"]["identity"] == [] and f["details"]["identity_only"] is False
    assert len(tasks(f["sys_id"])) == 1


# ------------------------------------------------------------------ olay tetikli doğrulama, kanıtlı kapanış (P1.3)
def source_run(source: str, *, state: str = "ok", completed: bool = True) -> str:
    """Kaynağın biten çalışması; döner: çalışma kimliği."""
    with owner() as c:
        return str(c.execute(
            """INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at, completed, breaker_state)
               VALUES (gen_random_uuid(), %s, 'snapshot', clock_timestamp(), clock_timestamp(), %s, %s)
               RETURNING run_id""", (source, completed, state)).fetchone()[0])


def runs(rid: str) -> list[dict]:
    with owner() as c:
        cur = c.execute("SELECT * FROM insight.quality_rule_run WHERE rule = %s ORDER BY id", (rid,))
        return [dict(zip([d.name for d in cur.description], r, strict=True)) for r in cur.fetchall()]


def task_events(task_id: str) -> list[dict]:
    with owner() as c:
        cur = c.execute("SELECT action, actor, detail FROM gov.task_event WHERE task = %s ORDER BY id", (task_id,))
        return [dict(zip([d.name for d in cur.description], r, strict=True)) for r in cur.fetchall()]


MONITORED = {"roles": ["Monitoring"], "observed_by": ["Virtualization"], "observed_within_hours": 24}


def test_healthy_source_run_re_evaluates_role_rules_and_closes_with_evidence(worker):
    """Zabbix çalışması sağlıklı bitince izlemeye bağlı kural zamanlamayı beklemeden değerlendirilir; kapanış notu
    Zabbix'in CI'ı hangi çalışmada, ne zaman gördüğünü yazar ve görev olayına (denetim izi) geçer."""
    tag = f"ket{uuid.uuid4().hex[:6]}"
    srv = ci(f"{tag}-srv", "cmdb_ci_linux_server", owned_by=person(), used_for="Production")
    seen(srv, "vCenter", 0.05)
    seen(srv, "Zabbix", 14)
    healthy_runs("Monitoring", "Virtualization")
    rid = rule(tag, "coverage_gap", MONITORED, scope_class="cmdb_ci_server", dimension="coverage")
    totals = cycle(worker)
    assert [r["trigger"] for r in runs(rid)] == ["schedule"] and totals["rules_triggered"] == 0
    [f] = findings(rid)
    [t] = tasks(f["sys_id"])
    # Sağlıksız (devre kesici uyarı) veya tamamlanmamış çalışma ve başka rolün çalışması tetiklemez
    source_run("Zabbix", state="warn")
    source_run("Zabbix", state="ok", completed=False)
    source_run("Defender")
    cycle(worker)
    assert len(runs(rid)) == 1
    # İzleme sunucuyu yeniden gördü; Zabbix çalışması sağlıklı bitti → kural hemen değerlendirilir
    zbx = source_run("Zabbix")
    seen(srv, "Zabbix", 0, run=zbx)
    totals = cycle(worker)
    assert totals["rules_triggered"] >= 1
    last = runs(rid)[-1]
    assert (last["trigger"], last["data_source"], str(last["source_run"]), last["requested_by"]) == (
        "source_run", "Zabbix", zbx, "evren:kural")
    assert last["status"] == "done" and last["resolved"] == 1
    [f2] = findings(rid)
    closure = f2["details"]["closure"]
    assert (closure["outcome"], closure["reason"]) == ("resolved", "fixed")
    assert closure["seen"] == [{"role": "Monitoring", "data_source": "Zabbix", "seen_at": closure["seen"][0]["seen_at"],
                                "run": zbx}]
    assert closure["run"] == {"id": last["id"], "trigger": "source_run", "data_source": "Zabbix", "source_run": zbx}
    [closed] = tasks(f["sys_id"])
    assert closed["sys_id"] == t["sys_id"] and (closed["state"], closed["outcome"]) == ("done", "resolved")
    assert closed["outcome_note"].startswith("Bulgu giderildi: İzleme rolünde Zabbix gördü (")
    assert f"çalışma {zbx[:8]}" in closed["outcome_note"] and "sağlıklı bitince" in closed["outcome_note"]
    ev = task_events(t["sys_id"])[-1]
    assert ev["action"] == "completed" and ev["detail"]["evidence"]["seen"][0]["run"] == zbx
    # Aynı çalışma yeniden tetiklemez
    cycle(worker)
    assert len(runs(rid)) == 2


def test_closure_without_fix_evidence_cancels_the_task(worker):
    """Kapsamdan çıkan CI (üretimden alındı) ve gözlemcinin artık görmediği CI (kapatıldı): bulgu kapanır ama düzeltme
    kanıtı yoktur; görev "giderildi" değil "iptal" diye kapanır, nedeni notta ve görev olayındadır."""
    tag = f"kei{uuid.uuid4().hex[:6]}"
    moved = ci(f"{tag}-a-tasinan", "cmdb_ci_linux_server", owned_by=person(), used_for="Production")
    off = ci(f"{tag}-b-kapanan", "cmdb_ci_linux_server", owned_by=person(), used_for="Production")
    for x in (moved, off):
        seen(x, "vCenter", 0.05)
    healthy_runs("Monitoring", "Virtualization")
    rid = rule(tag, "coverage_gap", MONITORED, scope_class="cmdb_ci_server",
               query=f"nameSTARTSWITH{tag}^used_for=Production", dimension="coverage")
    cycle(worker)
    by_ci = {f["ci_sys_id"]: f for f in findings(rid)}
    assert set(by_ci) == {moved, off}
    with owner() as c:
        c.execute("UPDATE cmdb.cmdb_ci SET used_for = 'Test' WHERE sys_id = %s", (moved,))
    seen(off, "vCenter", 3)  # 3 gündür sanallaştırma görmüyor
    request_run(rid)
    cycle(worker)
    after = {f["ci_sys_id"]: f for f in findings(rid)}
    assert after[moved]["details"]["closure"]["reason"] == "out_of_scope"
    assert after[off]["details"]["closure"]["reason"] == "not_running"
    for x, needle in ((moved, "kapsamında değil"), (off, "son 24 saatte görmüyor")):
        [t] = tasks(by_ci[x]["sys_id"])
        assert (t["state"], t["outcome"]) == ("cancelled", "cancelled")
        assert t["outcome_note"].startswith("Görev iptal:") and needle in t["outcome_note"]
        ev = task_events(t["sys_id"])[-1]
        assert ev["action"] == "cancelled" and ev["detail"]["evidence"]["outcome"] == "cancelled"


def test_source_run_trigger_respects_pending_requests_and_shadow_sources(worker):
    """Bekleyen elle istek varken tetik yeni istek açmaz; gölge kaynağın çalışması kapsam saymadığı için tetiklemez."""
    tag = f"ket{uuid.uuid4().hex[:6]}"
    srv = ci(f"{tag}-srv", "cmdb_ci_linux_server", used_for="Production")
    seen(srv, "vCenter", 0.05)
    healthy_runs("Monitoring", "Virtualization")
    rid = rule(tag, "coverage_gap", MONITORED, scope_class="cmdb_ci_server", dimension="coverage")
    cycle(worker)
    request_run(rid)
    source_run("Zabbix")
    cycle(worker)
    assert [r["trigger"] for r in runs(rid)] == ["schedule", "manual"]
    shadow = f"Golge{tag}"
    with owner() as c:  # ürün değişimi sınaması: aynı rolde gölge kaynak (ADR-0009)
        c.execute("""INSERT INTO ingest.data_source (name, label_tr, kind, role, role_rank, lifecycle)
                     VALUES (%s, 'Gölge izleme', 'monitoring', 'Monitoring', 9, 'shadow')""", (shadow,))
    try:
        source_run(shadow)
        cycle(worker)
        assert len(runs(rid)) == 2
    finally:
        with owner() as c:
            c.execute("DELETE FROM ingest.source_run WHERE data_source = %s", (shadow,))
            c.execute("DELETE FROM ingest.data_source WHERE name = %s", (shadow,))


# ------------------------------------------------------------------ kritikliğe göre öncelik (P1.4)
def service(name: str, criticality: str | None) -> str:
    with owner() as c:
        return c.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes)
                            VALUES ('cmdb_ci_service_business', %s, %s) RETURNING sys_id""",
                         (name, Jsonb({"busines_criticality": criticality} if criticality else {}))).fetchone()[0]


def carry(server: str, svc_id: str, tag: str) -> None:
    """Sunucu → üzerinde çalışan uygulama → uygulamaya bağımlı hizmet (etki yönü, ADR-0030)."""
    app = ci(f"{tag}-uyg-{uuid.uuid4().hex[:4]}", "cmdb_ci_appl")
    relate(app, server, "Runs on::Runs")
    relate(svc_id, app, "Depends on::Used by")


def test_task_priority_follows_criticality_of_the_carried_service(worker):
    """Sunucunun taşıdığı hizmet "1 - most critical": orta önemli kural → öncelik 2 (Yüksek), süre 7 gün (kuralınki 14);
    hizmet bağı olmayan sunucu → öncelik 4, kuralın süresi. Kritiklik düşerse öncelik düşer ama süre uzamaz; bağ
    kurulursa öncelik yükselir ve süre kısalır. Her değişiklik görev olayıdır."""
    tag = f"kpr{uuid.uuid4().hex[:6]}"
    sahip = person()
    kritik = ci(f"{tag}-a-kritik", "cmdb_ci_linux_server", owned_by=sahip)
    sade = ci(f"{tag}-b-sade", "cmdb_ci_linux_server", owned_by=sahip)
    satis = service(f"{tag} Online Satış", "1 - most critical")
    carry(kritik, satis, tag)
    rid = rule(tag, "missing_fields", {"fields": ["support_group"]}, scope_class="cmdb_ci_server",
               query=f"nameSTARTSWITH{tag}-")
    cycle(worker)
    fs = {f["ci_sys_id"]: f for f in findings(rid)}
    p = fs[kritik]["details"]["priority"]
    assert (p["priority"], p["impact"], p["urgency"], p["due_days"]) == (2, 1, 2, 7)
    assert p["service"]["name"] == f"{tag} Online Satış" and p["service"]["depth"] == 2
    [t1] = tasks(fs[kritik]["sys_id"])
    assert t1["priority"] == 2 and t1["priority_basis"]["service"]["sys_id"] == satis
    assert timedelta(days=6) < t1["due_at"] - t1["created_at"] <= timedelta(days=7, minutes=1)
    assert "Online Satış hizmetini taşıyor" in t1["description"]
    [t2] = tasks(fs[sade]["sys_id"])
    assert t2["priority"] == 4 and "hizmet bağı yok" in t2["priority_basis"]["text"]
    assert timedelta(days=13) < t2["due_at"] - t2["created_at"] <= timedelta(days=14, minutes=1)
    # Hizmetin kritikliği düştü: öncelik 4, süre aynı kalır
    with owner() as c:
        c.execute("UPDATE cmdb.cmdb_ci SET class_attributes = %s WHERE sys_id = %s",
                  (Jsonb({"busines_criticality": "3 - less critical"}), satis))
    # Sade sunucu artık en kritik hizmeti taşıyor: öncelik 2, süre kısalır
    carry(sade, service(f"{tag} Ödeme", "1 - most critical"), tag)
    request_run(rid)
    totals = cycle(worker)
    assert totals["tasks_reprioritized"] == 2
    a, b = tasks(fs[kritik]["sys_id"])[0], tasks(fs[sade]["sys_id"])[0]
    assert (a["priority"], a["due_at"]) == (4, t1["due_at"])
    assert b["priority"] == 2 and b["due_at"] < t2["due_at"]
    assert timedelta(days=6) < b["due_at"] - b["created_at"] <= timedelta(days=7, minutes=1)
    ev = task_events(t1["sys_id"])[-1]
    assert ev["action"] == "priority_changed" and (ev["detail"]["from"], ev["detail"]["to"]) == (2, 4)
    # Değişmeyen öncelik yeniden olay üretmez
    request_run(rid)
    assert cycle(worker)["tasks_reprioritized"] == 0


def test_priority_service_walk_ignores_retired_services_and_non_dependency_relations(worker):
    tag = f"kpw{uuid.uuid4().hex[:6]}"
    srv = ci(f"{tag}-srv", "cmdb_ci_linux_server")
    eski = service(f"{tag} Emekli hizmet", "1 - most critical")
    carry(srv, eski, tag)
    with owner() as c:
        c.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (eski,))
    yan = service(f"{tag} Yan hizmet", "1 - most critical")
    relate(yan, srv, "Connects to::Connected by")  # bağımlılık değil (impact: none)
    rid = rule(tag, "missing_fields", {"fields": ["support_group"]}, scope_class="cmdb_ci_server", open_task=False)
    cycle(worker)
    [f] = findings(rid)
    assert f["details"]["priority"]["impact"] == 3 and "service" not in f["details"]["priority"]


# --- S1.5b (ADR-0053): talep ile keşif karşılaştırması -----------------------------------------------------------------
def provisioned(ci_id: str, number: str, *, state: str = "completed", changed_days_ago: float = 5, cpu: int = 4,
                ram: int = 16384, status: str = "active", seen_days_ago: float = 0) -> None:
    """CI'ın self-service talebi (hazırlama rolü kaynak kaydı + etkin bağ)."""
    with owner() as c:
        c.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, attributes,
                                                        context, status, last_seen, last_changed)
                     VALUES ('SelfService', %s, 'cmdb_ci_linux_server', 'x', %s, %s, %s,
                             now() - make_interval(secs => %s), now() - make_interval(secs => %s))""",
                  (number, Jsonb({"cpu_count": cpu, "ram": ram}),
                   Jsonb({"request_number": number, "request_state": state}), status, seen_days_ago * 86400,
                   changed_days_ago * 86400))
        c.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by)
                     VALUES ('SelfService', %s, %s, 'rule', 'test')""", (number, ci_id))


def set_ci(ci_id: str, **cols) -> None:
    with owner() as c:
        for k, v in cols.items():
            value = Jsonb(v) if k == "class_attributes" else v
            c.execute(f"UPDATE cmdb.cmdb_ci SET {k} = %s WHERE sys_id = %s", (value, ci_id))  # sütun: test sabiti


def prov_rule(tag: str, params: dict) -> str:
    healthy_runs("Provisioning", "Virtualization", "Discovery")
    return rule(tag, "provisioning_gap", params, scope_class="cmdb_ci_server", dimension="coverage")


def test_provisioned_but_not_seen_opens_a_finding_and_closes_when_discovery_sees_it(worker):
    tag = f"hzr{uuid.uuid4().hex[:6]}"
    gone, ok, fresh = (ci(f"{tag}-{n}", "cmdb_ci_linux_server") for n in ("gorulmuyor", "gorulen", "yeni"))
    provisioned(gone, f"SS-{tag}-1")
    provisioned(ok, f"SS-{tag}-2")
    seen(ok, "vCenter", 1)
    provisioned(fresh, f"SS-{tag}-3", changed_days_ago=1)   # 3 günlük bekleme dolmadı
    rid = prov_rule(tag, {"check": "not_seen", "after_days": 3, "observed_by": ["Virtualization", "Discovery"],
                          "fresh_days": 7})
    cycle(worker)
    assert last_run(rid)["status"] == "done", last_run(rid)["note"]
    [f] = findings(rid)
    assert f["ci_name"] == f"{tag}-gorulmuyor" and f["details"]["request"] == f"SS-{tag}-1"
    assert f["details"]["text"] == f"SS-{tag}-1 talebi tamamlandı, ama gözlemci roller makineyi görmüyor."
    assert len(tasks(f["sys_id"])) == 1
    seen(gone, "BMC", 0)
    healthy_runs("Provisioning", "Virtualization", "Discovery")
    request_run(rid)
    cycle(worker)
    assert findings(rid)[0]["state"] == "resolved"


def test_seen_without_request_and_size_drift(worker):
    tag = f"tlp{uuid.uuid4().hex[:6]}"
    rogue, with_req, old = (ci(f"{tag}-{n}", "cmdb_ci_linux_server") for n in ("talepsiz", "talepli", "eski"))
    for x in (rogue, with_req, old):
        seen(x, "BMC", 0.5)
    set_ci(rogue, first_discovered="2026-12-05T00:00:00Z")
    set_ci(with_req, first_discovered="2026-12-05T00:00:00Z")
    set_ci(old, first_discovered="2026-10-01T00:00:00Z")      # self-service devreye alınmadan önce
    provisioned(with_req, f"SS-{tag}-9", cpu=4, ram=16384)
    set_ci(with_req, class_attributes={"cpu_count": 8, "ram": 16000})   # CPU iki katı; bellek payın içinde
    rid = prov_rule(tag, {"check": "no_request", "since": "2026-12-01", "observed_by": ["Discovery"],
                          "fresh_days": 7})
    cycle(worker)
    assert [f["ci_name"] for f in findings(rid)] == [f"{tag}-talepsiz"]
    drift = prov_rule(f"{tag}-", {"check": "size_drift", "tolerance_pct": 10, "observed_by": ["Discovery"],
                                  "fresh_days": 7})
    cycle(worker)
    [f] = findings(drift)
    assert f["ci_name"] == f"{tag}-talepli" and f["details"]["requested"] == {"cpu_count": 4, "ram": 16384}
    assert f["details"]["text"] == f"SS-{tag}-9: CPU istenen 4, gözlenen 8."


def test_pending_install_whose_request_disappeared(worker):
    tag = f"ktb{uuid.uuid4().hex[:6]}"
    orphan, live = (ci(f"{tag}-{n}", "cmdb_ci_linux_server") for n in ("sahipsiz", "suren"))
    set_ci(orphan, install_status=4)
    set_ci(live, install_status=4)
    provisioned(orphan, f"SS-{tag}-1", state="approved", status="missing", seen_days_ago=3)
    provisioned(live, f"SS-{tag}-2", state="in_progress")
    rid = prov_rule(tag, {"check": "orphan_pending", "after_days": 1})
    cycle(worker)
    [f] = findings(rid)
    assert f["ci_name"] == f"{tag}-sahipsiz" and "kaynakta artık görünmüyor" in f["details"]["text"]
    assert f["details"]["reported"] is False


# ---------------------------------------------------------------------- S1.7 (F1-09): kalan sağlık ölçümleri
def _metric(h: dict, dim: str, mid: str) -> dict:
    return next(m for m in h["dimensions"][dim]["metrics"] if m["id"] == mid)


def _health(worker: GovernanceWorker) -> dict:
    with worker.open() as conn:
        return measure_health(conn, worker.metadata)


def _key(ci_id: str, key_type: str, value: str, family: str = "cmdb_ci_hardware") -> None:
    with owner() as c:
        c.execute("INSERT INTO ingest.identity_profile (ci_sys_id, class_name, family) VALUES (%s, 'cmdb_ci_linux_server', %s) "
                  "ON CONFLICT DO NOTHING", (ci_id, family))
        c.execute("INSERT INTO ingest.identity_key (key_type, family, value, ci_sys_id) VALUES (%s, %s, %s, %s)",
                  (key_type, family, value, ci_id))


def test_duplicate_candidates_use_strong_keys_in_one_family_and_the_review_queue(worker):
    tag = f"kmk{uuid.uuid4().hex[:6]}"
    before = _metric(_health(worker), "correctness", "duplicates")
    a, b = ci(f"{tag}-a", "cmdb_ci_linux_server"), ci(f"{tag}-b", "cmdb_ci_linux_server")
    _key(a, "serial", f"SER{tag}")
    _key(b, "serial", f"SER{tag}")  # aynı seri, aynı aile: mükerrer adayı
    n1, n2 = ci(f"{tag}-n1", "cmdb_ci_linux_server"), ci(f"{tag}-n2", "cmdb_ci_linux_server")
    _key(n1, "name", f"{tag}-ortak")
    _key(n2, "name", f"{tag}-ortak")  # ad tek başına kimlik değildir (kural 7)
    v1, v2 = ci(f"{tag}-v1", "cmdb_ci_linux_server"), ci(f"{tag}-v2", "cmdb_ci_vm_instance")
    _key(v1, "uuid", f"UUID{tag}")
    _key(v2, "uuid", f"UUID{tag}", family="cmdb_ci_vm_object")  # VM nesnesi ile misafir sunucu: farklı aile
    r1, r2 = ci(f"{tag}-r1", "cmdb_ci_linux_server"), ci(f"{tag}-r2", "cmdb_ci_linux_server")
    _key(r1, "mac", f"00:11:{tag}")
    _key(r2, "mac", f"00:11:{tag}")
    with owner() as c:  # biri emekli: aday sayılmaz
        c.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = %s", (r2,))
    q1, q2 = ci(f"{tag}-q1", "cmdb_ci_linux_server"), ci(f"{tag}-q2", "cmdb_ci_linux_server")
    with owner() as c:
        c.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash, last_seen)
                     VALUES ('Zabbix', %s, 'cmdb_ci_linux_server', 'x', now())""", (f"{tag}-z",))
        c.execute("""INSERT INTO ingest.match_candidate (data_source, source_key, reason, candidates)
                     VALUES ('Zabbix', %s, 'Kural 2 CI ile eşleşti', %s)""",
                  (f"{tag}-z", Jsonb([{"sys_id": q1, "probability": 0.9}, {"sys_id": q2, "probability": 0.9}])))
        flagged = {r[0] for r in c.execute("SELECT ci_sys_id FROM ingest.duplicate_candidate").fetchall()}
    assert {a, b, q1, q2} <= flagged and not {n1, n2, v1, v2, r1, r2} & flagged
    after = _metric(_health(worker), "correctness", "duplicates")
    assert after["total"] - after["good"] == before["total"] - before["good"] + 4
    assert after["scope"] == "mukerrer-adayi" and {x["label"] for x in after["breakdown"]} >= {
        "Güçlü kimlik anahtarı başka bir CI'da", "Eşleştirme kuyruğunda birden çok aday"}


def test_dangling_references_count_per_field_and_skip_empty_reference_tables(worker):
    tag = f"kkr{uuid.uuid4().hex[:6]}"
    reg = worker.metadata.sources
    healthy_runs(*{s.role for s in reg.sources.values() if reg.writes_references(s.name)})
    before = _metric(_health(worker), "correctness", "references")
    ghost = uuid.uuid4().hex
    with owner() as c:
        empty_dept = c.execute("SELECT NOT EXISTS (SELECT 1 FROM ref.cmn_department)").fetchone()[0]
        bad = c.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, owned_by, support_group)
                           VALUES ('cmdb_ci_linux_server', %s, %s, %s) RETURNING sys_id""",
                        (f"{tag}-kopuk", ghost, ghost)).fetchone()[0]
        good_user = c.execute("SELECT sys_id FROM ref.sys_user LIMIT 1").fetchone()[0]
        c.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, owned_by) VALUES ('cmdb_ci_linux_server', %s, %s)",
                  (f"{tag}-tamam", good_user))
        # CI başvurusu (sınıfa özgü alan): ağ bağdaştırıcısının bağlı olduğu CI artık yok
        c.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes)
                     VALUES ('cmdb_ci_network_adapter', %s, %s)""", (f"{tag}-nic", Jsonb({"cmdb_ci": uuid.uuid4().hex})))
        if empty_dept:  # hedef tablosu boş alan ölçülmez (referans verisi gelmemiş)
            c.execute("INSERT INTO cmdb.cmdb_ci (sys_class_name, name, department) VALUES ('cmdb_ci_linux_server', %s, %s)",
                      (f"{tag}-dept", uuid.uuid4().hex))
    m = _metric(_health(worker), "correctness", "references")
    assert m["found"] == before["found"] + 2 and m["pct"] is not None and m["scope"] == "kopuk-referans"
    labels = {x["label"]: x["count"] for x in m["breakdown"]}
    assert labels["Sahibi"] >= 1 and labels["Destek grubu"] >= 1 and labels["Bağlı olduğu CI"] >= 1
    if empty_dept:
        assert "Departman" in m["skipped"] and "Departman" not in labels
    assert bad


def test_dangling_references_are_not_scored_when_the_reference_source_is_unhealthy(worker):
    reg = worker.metadata.sources
    names = [s.name for s in reg.sources.values() if reg.writes_references(s.name)]
    with owner() as c:  # referans verisini yazan kaynağın son çalışması devre kesicide kaldı
        for n in names:
            c.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at, completed,
                                                         breaker_state)
                         VALUES (gen_random_uuid(), %s, 'snapshot', clock_timestamp(), clock_timestamp(), true, 'open')""",
                      (n,))
    try:
        m = _metric(_health(worker), "correctness", "references")
        assert names and m["pct"] is None and "sağlıklı değil" in m["note"] and m["total"] == 0
        healthy_runs(*{reg.role_of(n) for n in names})
        with owner() as c:  # süren (bitmemiş) çalışma kararı değiştirmez
            for n in names:
                c.execute("INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, completed) "
                          "VALUES (gen_random_uuid(), %s, 'snapshot', clock_timestamp(), false)", (n,))
        assert _metric(_health(worker), "correctness", "references")["pct"] is not None
    finally:
        healthy_runs(*{reg.role_of(n) for n in names})


def test_attestation_rate_counts_valid_attestations_of_current_owners_only(worker):
    tag = f"kso{uuid.uuid4().hex[:6]}"
    owner_id, other = person(), person()
    before = _metric(_health(worker), "compliance", "attestation")
    with owner() as c:
        def make(name, status, days_ago, by, **extra):
            return c.execute(
                """INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for, owned_by, attestation_status, attested_date,
                                             attested_by, install_status)
                   VALUES ('cmdb_ci_linux_server', %s, 'Production', %s, %s, now() - make_interval(days => %s), %s, %s)
                   RETURNING sys_id""",
                (f"{tag}-{name}", owner_id, status, days_ago, by, extra.get("install_status", 1))).fetchone()[0]
        # geçerli; süresi dolmuş (üretim politikası 180 gün); onaylayan bugün sorumlu değil; reddedilmiş
        made = [make("gecerli", "Attested", 10, owner_id), make("suresi-dolmus", "Attested", 400, owner_id),
                make("baskasi-onaylamis", "Attested", 10, other), make("reddedilmis", "Rejected", 10, owner_id)]
        make("emekli", "Attested", 400, owner_id, install_status=7)  # kapsam dışı
    try:
        m = _metric(_health(worker), "compliance", "attestation")
        assert m["total"] == before["total"] + 4 and m["good"] == before["good"] + 1 and m["scope"] == "onay-gecersiz"
    finally:  # paylaşılan veritabanında başka sınamaların onay süresi işini etkilemesin: test CI'ları emekliye
        with owner() as c:
            c.execute("UPDATE cmdb.cmdb_ci SET install_status = 7 WHERE sys_id = ANY(%s)", (made,))


def test_health_ignores_empty_inputs_without_failing(worker):
    """Boş veri: ölçülemeyen ölçüm puana katılmaz (paydası 0 → yok), boyut puanı yine hesaplanır."""
    from evren_core.health import Ratio, dimension_score

    assert dimension_score([Ratio(0, 0), Ratio(3, 4)]) == 75.0 and dimension_score([Ratio(0, 0)]) is None
    h = _health(worker)
    for dim in h["dimensions"].values():
        for m in dim["metrics"]:
            assert (m["pct"] is None) == (m["total"] == 0)


def test_lifecycle_rule_names_product_and_resolves_after_upgrade(worker):
    """Z1.4 (ADR-0068): yaşam sonu kuralı desteği biten işletim sistemi ve veritabanı sürümünü bulur, bulgu ürünü ve
    bitişi yazar, sahibine görev açar; yükseltilince bulgu kapanır. Destekteki sistem bulgu olmaz."""
    tag = f"kys{uuid.uuid4().hex[:6]}"
    sahip = person()
    with owner() as c:
        def add(name: str, cls: str, attrs: dict) -> str:
            return c.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, owned_by, class_attributes)
                                VALUES (%s, %s, %s, %s) RETURNING sys_id""", (cls, name, sahip, Jsonb(attrs))).fetchone()[0]
        old = add(f"{tag}-eski", "cmdb_ci_win_server", {"os": "Microsoft Windows Server 2012 R2 Standard"})
        add(f"{tag}-guncel", "cmdb_ci_linux_server", {"os": "Red Hat Enterprise Linux 9.4"})
        add(f"{tag}-vt", "cmdb_ci_db_mssql_instance", {"version": "13.0.6300.2"})
    rid = rule(tag, "lifecycle_risk", {"states": ["ended", "ending"]}, scope_class="cmdb_ci", dimension="compliance")
    cycle(worker)
    found = findings(rid)
    assert [f["ci_name"] for f in found] == [f"{tag}-eski", f"{tag}-vt"], last_run(rid)
    texts = {f["ci_name"]: f["details"]["text"] for f in found}
    assert texts[f"{tag}-eski"] == "Windows Server 2012 R2: desteği bitti (10.10.2023)"
    assert texts[f"{tag}-vt"] == "SQL Server 2016: desteği bitti (14.07.2026)"
    eski = next(f for f in found if f["ci_name"] == f"{tag}-eski")
    assert eski["details"]["product"] == "windows-server-2012-r2" and eski["details"]["state"] == "ended"
    t = tasks(eski["sys_id"])
    assert len(t) == 1 and t[0]["assignee_user"] == sahip
    # Yükseltme: işletim sistemi değişti → sonraki çalışmada bulgu kapanır
    with owner() as c:
        c.execute("UPDATE cmdb.cmdb_ci SET class_attributes = class_attributes || %s WHERE sys_id = %s",
                  (Jsonb({"os": "Microsoft Windows Server 2022 Standard"}), old))
    request_run(rid)
    cycle(worker)
    states = {f["ci_name"]: f["state"] for f in findings(rid)}
    assert states[f"{tag}-eski"] == "resolved" and states[f"{tag}-vt"] != "resolved"



def free_octet(c: psycopg.Connection) -> int:
    """Veritabanında hiçbir ağın ya da IP'nin kullanmadığı 10.X ikinci okteti. Testler aynı veritabanını paylaşır;
    etiketten türetilen oktet (256 olasılık) başka testin ağıyla çakışınca 'en dar ağ' öteki teste düşüyordu."""
    used = {int(r[0]) for r in c.execute(
        """SELECT split_part(v, '.', 2) FROM (SELECT class_attributes->>'subnet' AS v FROM cmdb.cmdb_ci
                                           UNION ALL SELECT ip_address::text FROM cmdb.cmdb_ci) x
            WHERE v LIKE '10.%'""") if r[0].isdigit()}
    return secrets.choice([n for n in range(1, 255) if n not in used])


def net_ci(name: str, cls: str, *, used_for: str | None, attrs: dict, ip: str | None = None,
           owned_by: str | None = None) -> str:
    with owner() as c:
        return c.execute("""INSERT INTO cmdb.cmdb_ci (sys_class_name, name, used_for, ip_address, owned_by, class_attributes)
                            VALUES (%s, %s, %s, %s, %s, %s) RETURNING sys_id""",
                         (cls, name, used_for, ip, owned_by, Jsonb(attrs))).fetchone()[0]


def test_production_server_in_test_vlan_is_found_by_subnet_or_membership(worker):
    """C1.5 (ADR-0086): test VLAN'ının alt ağındaki üretim sunucusu bulgu olur (ağ, numara, alt ağ, nasıl bulunduğu);
    alt ağdan bulunamayan sunucu VLAN üyeliği ilişkisiyle bulunur; amacı boş IP ağı içeren VLAN'ın amacını alır; en dar
    alt ağ seçilir; test sunucusu ve üretim ağındaki üretim sunucusu bulgu olmaz; sunucu üretim ağına taşınınca kapanır."""
    tag = f"ag{uuid.uuid4().hex[:6]}"
    sahip = person()
    with owner() as c:
        oct2 = free_octet(c)
    net_ci(f"{tag}-VLAN10-TEST", "cmdb_ci_vlan", used_for="Test", attrs={"vlan_id": "10", "subnet": f"10.{oct2}.10.0/24"})
    net_ci(f"{tag}-VLAN20-PROD", "cmdb_ci_vlan", used_for="Production", attrs={"vlan_id": "20", "subnet": f"10.{oct2}.20.0/24"})
    test_vlan2 = net_ci(f"{tag}-VLAN30-DEV", "cmdb_ci_vlan", used_for="Development", attrs={"vlan_id": "30"})
    ipnet = net_ci(f"{tag}-net30", "cmdb_ci_ip_network", used_for=None, attrs={"subnet": f"10.{oct2}.30.0/24"})
    relate(test_vlan2, ipnet, "Contains::Contained by")
    # Geniş üretim bloğu: dar test alt ağı onun içinde; en dar ağ kazanmalı
    net_ci(f"{tag}-blok", "cmdb_ci_ip_network", used_for="Production", attrs={"subnet": f"10.{oct2}.0.0/16"})
    moved = net_ci(f"{tag}-app01", "cmdb_ci_linux_server", used_for="Production", attrs={}, ip=f"10.{oct2}.10.15",
                   owned_by=sahip)
    net_ci(f"{tag}-app02", "cmdb_ci_linux_server", used_for="Production", attrs={}, ip=f"10.{oct2}.30.7", owned_by=sahip)
    member = net_ci(f"{tag}-app03", "cmdb_ci_win_server", used_for="Production", attrs={}, ip=None, owned_by=sahip)
    vlan10 = owner().execute("SELECT sys_id FROM cmdb.cmdb_ci WHERE name = %s", (f"{tag}-VLAN10-TEST",)).fetchone()[0]
    relate(vlan10, member, "Members::Member of")
    net_ci(f"{tag}-test01", "cmdb_ci_linux_server", used_for="Test", attrs={}, ip=f"10.{oct2}.10.16", owned_by=sahip)
    net_ci(f"{tag}-prod01", "cmdb_ci_linux_server", used_for="Production", attrs={}, ip=f"10.{oct2}.20.9", owned_by=sahip)
    rid = rule(tag, "network_mismatch", {"network_used_for": ["Test", "Development", "QA"], "ci_used_for": ["Production"]},
               scope_class="cmdb_ci_server", dimension="compliance")
    cycle(worker)
    found = {f["ci_name"]: f for f in findings(rid)}
    assert set(found) == {f"{tag}-app01", f"{tag}-app02", f"{tag}-app03"}, last_run(rid)
    d1 = found[f"{tag}-app01"]["details"]
    assert d1["network"] == f"{tag}-VLAN10-TEST" and d1["vlan_id"] == "10" and d1["how"] == "subnet"
    assert d1["text"] == (f"Üretim CI'ı test amaçlı VLAN'da: {tag}-VLAN10-TEST (VLAN 10, 10.{oct2}.10.0/24); "
                          f"IP adresi 10.{oct2}.10.15 bu alt ağda.")
    d2 = found[f"{tag}-app02"]["details"]
    assert d2["network"] == f"{tag}-net30" and d2["network_used_for"] == "Development"
    assert "geliştirme amaçlı IP ağında" in d2["text"]
    assert found[f"{tag}-app03"]["details"]["how"] == "relation"
    assert "VLAN üyeliği ilişkisiyle bağlı" in found[f"{tag}-app03"]["details"]["text"]
    assert tasks(found[f"{tag}-app01"]["sys_id"])[0]["assignee_user"] == sahip
    # Ters kural: üretim ağındaki test sunucusu. test01 geniş üretim bloğunun içinde ama en dar ağı test VLAN'ı → bulgu yok
    rev = rule(f"{tag}r", "network_mismatch", {"network_used_for": ["Production"], "ci_used_for": ["Test"]},
               scope_class="cmdb_ci_server", query=f"nameSTARTSWITH{tag}", dimension="compliance")
    lost = net_ci(f"{tag}-test02", "cmdb_ci_linux_server", used_for="Test", attrs={}, ip=f"10.{oct2}.20.30")
    cycle(worker)
    assert [f["ci_name"] for f in findings(rev)] == [f"{tag}-test02"], last_run(rev)
    assert lost
    # Taşındı: üretim VLAN'ına geçti → bulgu kapanır
    with owner() as c:
        c.execute("UPDATE cmdb.cmdb_ci SET ip_address = %s WHERE sys_id = %s", (f"10.{oct2}.20.15", moved))
    request_run(rid)
    cycle(worker)
    states = {f["ci_name"]: f["state"] for f in findings(rid)}
    assert states[f"{tag}-app01"] == "resolved" and states[f"{tag}-app02"] != "resolved"


def test_certificate_expiry_names_users_and_routes_task_to_user_owner(worker):
    """C1.5 (ADR-0086): süresi dolan ve 30 gün içinde dolacak sertifika bulgu olur, uzak bitişli olmaz; bulgu kalan günü
    ve kullananları yazar; sahibi boş sertifikanın görevi onu kullanan sunucunun sahibine açılır (ilişkinin iki yönü de
    sayılır); yenilenince (bitiş ileri) kapanır."""
    tag = f"srt{uuid.uuid4().hex[:6]}"
    sahip = person()
    with owner() as c:
        def cert(name: str, days: int) -> str:
            return c.execute(
                """INSERT INTO cmdb.cmdb_ci (sys_class_name, name, class_attributes)
                   VALUES ('cmdb_ci_certificate', %s, jsonb_build_object('subject_common_name', %s::text,
                           'valid_to', to_char((now() + make_interval(days => %s)) AT TIME ZONE 'UTC',
                                               'YYYY-MM-DD"T"HH24:MI:SS"+00:00"'),
                           'fingerprint', md5(%s))) RETURNING sys_id""",
                (name, f"{name}.kurum.test", days, name)).fetchone()[0]
        soon = cert(f"{tag}-portal", 12)
        expired = cert(f"{tag}-eski", -3)
        cert(f"{tag}-uzak", 200)
    lb = ci(f"{tag}-lb01", "cmdb_ci_lb", owned_by=sahip)
    web = ci(f"{tag}-web01", "cmdb_ci_linux_server")
    relate(lb, soon, "Uses::Used by")
    relate(soon, web, "Uses::Used by")  # keşif tipi ters yazabilir: iki yön de kullanan sayılır
    rid = rule(tag, "certificate_expiry", {"days": 30}, scope_class="cmdb_ci_certificate", dimension="compliance")
    cycle(worker)
    found = {f["ci_name"]: f for f in findings(rid)}
    assert set(found) == {f"{tag}-portal", f"{tag}-eski"}, last_run(rid)
    text = found[f"{tag}-portal"]["details"]["text"]
    assert text.startswith(f"{tag}-portal.kurum.test: süresi 11 gün sonra doluyor") or \
        text.startswith(f"{tag}-portal.kurum.test: süresi 12 gün sonra doluyor"), text
    assert text.endswith(f"kullanan: {tag}-lb01, {tag}-web01.")
    assert "gün önce doldu" in found[f"{tag}-eski"]["details"]["text"]
    assert "kullanan CI kayıtlı değil" in found[f"{tag}-eski"]["details"]["text"]
    t = tasks(found[f"{tag}-portal"]["sys_id"])
    assert len(t) == 1 and t[0]["assignee_user"] == sahip and f"{tag}-lb01 CI'ının sorumlusuna" in t[0]["description"]
    assert tasks(found[f"{tag}-eski"]["sys_id"])[0]["assignee_user"] is None  # sahipsiz, kullananı yok: kanal varsayılanı
    with owner() as c:
        c.execute("""UPDATE cmdb.cmdb_ci SET class_attributes = class_attributes || jsonb_build_object('valid_to',
                       to_char((now() + interval '400 days') AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"+00:00"'))
                     WHERE sys_id = %s""", (soon,))
    request_run(rid)
    cycle(worker)
    states = {f["ci_name"]: f["state"] for f in findings(rid)}
    assert states[f"{tag}-portal"] == "resolved" and states[f"{tag}-eski"] != "resolved"
    assert expired


def test_customer_scope_conflict_finds_differing_unresolved_and_mixed_scopes(worker):
    """T1.2 (ADR-0102): bağlayıcı örneğinin müşteri kapsamı ile CI'ın şirketi çelişirse, kapsam müşteri bayraklı tek bir
    şirkete çözülmezse ya da iki müşterinin kapsamı tek CI'daysa bulgu olur. Şirketi kapsamla uyan (takma ad kanonik
    kayda çözülür), şirketi boş (uzlaştırıcı yazacak) ve kapsamsız CI bulgu olmaz. Görev çalışanı dar görünümü okur."""
    tag = f"msk{uuid.uuid4().hex[:6]}"
    a, alias, b = (uuid.uuid4().hex for _ in range(3))
    with owner() as c:
        c.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true), (%s, %s, true)",
                  (a, f"Anadolu {tag}", b, f"Bora {tag}"))
        c.execute("INSERT INTO ref.core_company (sys_id, name, canonical) VALUES (%s, %s, %s)", (alias, f"Ana {tag}", a))

    def scoped(name: str, company: str | None, *scopes: str) -> str:
        ci_id = ci(name, "cmdb_ci_linux_server")
        with owner() as c:
            c.execute("UPDATE cmdb.cmdb_ci SET company = %s WHERE sys_id = %s", (company, ci_id))
            for i, scope in enumerate(scopes):
                key = f"{name}-{i}"
                c.execute("""INSERT INTO ingest.source_record (data_source, source_key, class_hint, content_hash,
                                                                last_seen, context)
                             VALUES ('vCenter', %s, 'cmdb_ci_linux_server', 'x', now(),
                                     jsonb_build_object('customer_scope', %s::text, 'diger', 'gizli'))""", (key, scope))
                c.execute("""INSERT INTO ingest.identity_link (data_source, source_key, ci_sys_id, method, decided_by)
                             VALUES ('vCenter', %s, %s, 'rule', 'test')""", (key, ci_id))
        return ci_id

    scoped(f"{tag}-uyan", alias, f"ANADOLU {tag}")               # takma ad kanonik müşteriye çözülür: uyumlu
    scoped(f"{tag}-bos", None, f"Bora {tag}")                     # şirket boş: uzlaştırıcı yazar, bulgu değil
    ci(f"{tag}-saglayici", "cmdb_ci_linux_server")                # kapsamsız: paylaşılan altyapı
    farkli = scoped(f"{tag}-farkli", b, f"Anadolu {tag}")
    scoped(f"{tag}-cozulmez", None, f"Bilinmeyen {tag}")
    scoped(f"{tag}-karisik", a, f"Anadolu {tag}", f"Bora {tag}")
    rid = rule(tag, "customer_scope_conflict", {}, scope_class="cmdb_ci", dimension="correctness")
    cycle(worker)
    found = {f["ci_name"]: f for f in findings(rid)}
    assert set(found) == {f"{tag}-farkli", f"{tag}-cozulmez", f"{tag}-karisik"}, last_run(rid)
    assert found[f"{tag}-farkli"]["details"]["reason"] == "differs"
    assert found[f"{tag}-farkli"]["details"]["text"] == \
        f"CI'ın şirketi Bora {tag}, ama vCenter onu Anadolu {tag} müşterisinin kapsamında görüyor."
    assert found[f"{tag}-cozulmez"]["details"]["reason"] == "unresolved"
    assert f"Bilinmeyen {tag}" in found[f"{tag}-cozulmez"]["details"]["text"]
    mixed = found[f"{tag}-karisik"]["details"]
    assert mixed["reason"] == "multiple" and mixed["scopes"] == [f"Anadolu {tag}", f"Bora {tag}"]
    assert "gizli" not in str(found)  # bağlamın kalanı bulguya girmez
    # İnsan şirketi düzeltince bulgu kapanır
    with owner() as c:
        c.execute("UPDATE cmdb.cmdb_ci SET company = %s WHERE sys_id = %s", (a, farkli))
    request_run(rid)
    cycle(worker)
    states = {f["ci_name"]: f["state"] for f in findings(rid)}
    assert states[f"{tag}-farkli"] == "resolved" and states[f"{tag}-karisik"] != "resolved"


def test_network_mismatch_stays_within_the_customer(worker):
    """T1.3 (ADR-0102): iki müşterinin aynı özel alt ağı birbirine karışmaz. Müşteri A'nın üretim sunucusu B'nin aynı
    adresli test VLAN'ında sayılmaz; kendi test VLAN'ındaysa bulgu olur. Sağlayıcının (müşterisiz, paylaşılan) ağı her
    CI için geçerlidir."""
    tag = f"mag{uuid.uuid4().hex[:6]}"
    a, b = uuid.uuid4().hex, uuid.uuid4().hex
    with owner() as c:
        oct2 = free_octet(c)
        c.execute("INSERT INTO ref.core_company (sys_id, name, customer) VALUES (%s, %s, true), (%s, %s, true)",
                  (a, f"Anadolu {tag}", b, f"Bora {tag}"))

    def owned(sys_id: str, company: str | None) -> str:
        with owner() as c:
            c.execute("UPDATE cmdb.cmdb_ci SET company = %s WHERE sys_id = %s", (company, sys_id))
        return sys_id

    # Aynı alt ağ iki müşteride: A'da üretim, B'de test
    owned(net_ci(f"{tag}-A-PROD", "cmdb_ci_vlan", used_for="Production",
                 attrs={"vlan_id": "10", "subnet": f"10.{oct2}.10.0/24"}), a)
    owned(net_ci(f"{tag}-B-TEST", "cmdb_ci_vlan", used_for="Test",
                 attrs={"vlan_id": "10", "subnet": f"10.{oct2}.10.0/24"}), b)
    # Sağlayıcının paylaşılan test ağı
    net_ci(f"{tag}-ORTAK-TEST", "cmdb_ci_vlan", used_for="Test", attrs={"vlan_id": "99", "subnet": f"10.{oct2}.99.0/24"})
    owned(net_ci(f"{tag}-a-app", "cmdb_ci_linux_server", used_for="Production", attrs={}, ip=f"10.{oct2}.10.5"), a)
    owned(net_ci(f"{tag}-b-app", "cmdb_ci_linux_server", used_for="Production", attrs={}, ip=f"10.{oct2}.10.5"), b)
    owned(net_ci(f"{tag}-a-ortak", "cmdb_ci_linux_server", used_for="Production", attrs={}, ip=f"10.{oct2}.99.5"), a)
    rid = rule(tag, "network_mismatch", {"network_used_for": ["Test"], "ci_used_for": ["Production"]},
               scope_class="cmdb_ci_server", dimension="compliance")
    cycle(worker)
    found = {f["ci_name"]: f["details"] for f in findings(rid)}
    assert set(found) == {f"{tag}-b-app", f"{tag}-a-ortak"}, last_run(rid)
    assert found[f"{tag}-b-app"]["network"] == f"{tag}-B-TEST"
    assert found[f"{tag}-a-ortak"]["network"] == f"{tag}-ORTAK-TEST"
