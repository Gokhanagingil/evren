"""Testler için kendi kendine yeterli senaryolar (API ve tarayıcı testleri ortak kullanır)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from evren_core.envelope import IngestRecord
from evren_core.metadata import load_metadata
from evren_reconciler import ReconcilerStore

REPO = Path(__file__).resolve().parents[3]


def make_review_item() -> tuple[str, str, str]:
    """Kendi mükerrer senaryosu: iki SN kaydı aynı adla, izleme kaydı ad ile ikisine de uyar → inceleme."""
    md = load_metadata(REPO / "metadata")
    tag = uuid.uuid4().hex[:8]
    a, b = uuid.uuid4().hex, uuid.uuid4().hex
    now = datetime.now(UTC)
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        store = ReconcilerStore(conn, md)
        sn = store.start_run(uuid.uuid4(), "ServiceNow")
        for sid, serial in ((a, f"CZJ{tag}A"), (b, f"CZJ{tag}B")):
            store.import_record(IngestRecord(data_source="ServiceNow", run_id=sn, source_key=sid,
                                             class_hint="cmdb_ci_linux_server",
                                             attributes={"name": f"dup-{tag}", "serial_number": serial}, observed_at=now), sid)
        zb = store.start_run(uuid.uuid4(), "Zabbix")
        res = store.apply(IngestRecord(data_source="Zabbix", run_id=zb, source_key=f"z-{tag}",
                                       class_hint="cmdb_ci_linux_server", attributes={"name": f"dup-{tag}"}, observed_at=now))
        assert res.outcome == "review"
        item = conn.execute("SELECT sys_id FROM ingest.match_candidate WHERE source_key = %s AND status = 'open'",
                            (f"z-{tag}",)).fetchone()[0]
    return item, a, f"z-{tag}"




def make_suspended_item(with_other_source: bool = True) -> tuple[str, str, str]:
    """Askıya alınan bağ (Q2, ADR-0111): keşif kaydı CI'a bağlı, sonra başka seriyle gelir → bağ askıda, kayıt kuyrukta.

    ``with_other_source`` ise izleme kaynağı aynı CI'ı eski seriyle bildirmeyi sürdürür (birleştirme engellenir).
    Döner: (kuyruk kaydı, CI sys_id, kaynak anahtarı).
    """
    md = load_metadata(REPO / "metadata")
    tag = uuid.uuid4().hex[:8]
    now = datetime.now(UTC)
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        store = ReconcilerStore(conn, md)
        bmc = store.start_run(uuid.uuid4(), "BMC")
        ci = store.apply(IngestRecord(data_source="BMC", run_id=bmc, source_key=f"sp-{tag}", observed_at=now,
                                      class_hint="cmdb_ci_linux_server",
                                      attributes={"name": f"sp-{tag}", "serial_number": f"CZS{tag}A"})).ci_sys_id
        if with_other_source:
            zb = store.start_run(uuid.uuid4(), "Zabbix")
            assert store.apply(IngestRecord(data_source="Zabbix", run_id=zb, source_key=f"spz-{tag}", observed_at=now,
                                            class_hint="cmdb_ci_linux_server",
                                            attributes={"name": f"sp-{tag}", "serial_number": f"CZS{tag}A"})).ci_sys_id == ci
        again = store.start_run(uuid.uuid4(), "BMC")
        res = store.apply(IngestRecord(data_source="BMC", run_id=again, source_key=f"sp-{tag}", observed_at=now,
                                       class_hint="cmdb_ci_linux_server",
                                       attributes={"name": f"sp-{tag}", "serial_number": f"CZS{tag}B"}))
        assert res.outcome == "review" and res.ci_sys_id == ci
        item = conn.execute("SELECT sys_id FROM ingest.match_candidate WHERE source_key = %s AND status = 'open'",
                            (f"sp-{tag}",)).fetchone()[0]
    return item, ci, f"sp-{tag}"


def make_wrong_merge() -> tuple[str, dict[str, str], str]:
    """Kendi yanlış birleştirme senaryosu: keşif ve sanallaştırma kaydı aynı seriyle tek CI'a bağlanır.

    Döner: (CI sys_id, {kaynak: bağ sys_id}, etiket). Sanallaştırma kaydı bellek ve CPU bildirir (yalnız o).
    """
    md = load_metadata(REPO / "metadata")
    tag = uuid.uuid4().hex[:8]
    now = datetime.now(UTC)
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        store = ReconcilerStore(conn, md)
        bmc = store.start_run(uuid.uuid4(), "BMC")
        ci = store.apply(IngestRecord(data_source="BMC", run_id=bmc, source_key=f"wm-b-{tag}",
                                      class_hint="cmdb_ci_linux_server", observed_at=now,
                                      attributes={"name": f"wm-{tag}", "serial_number": f"CZW{tag}",
                                                  "os": "RHEL 9.4"})).ci_sys_id
        vc = store.start_run(uuid.uuid4(), "vCenter")
        res = store.apply(IngestRecord(data_source="vCenter", run_id=vc, source_key=f"wm-v-{tag}",
                                       class_hint="cmdb_ci_linux_server", observed_at=now,
                                       attributes={"name": f"wm-{tag}", "serial_number": f"CZW{tag}", "ram": 16384}))
        assert res.ci_sys_id == ci, res
        links = dict(conn.execute("SELECT data_source, sys_id FROM ingest.identity_link WHERE ci_sys_id = %s AND active",
                                  (ci,)).fetchall())
    return ci, links, tag


def apply_pending_splits() -> list[str]:
    """Uzlaştırıcıyı bir tur çalıştırır (üretimde sürekli çalışan servis); sonuç CI'larını döner."""
    md = load_metadata(REPO / "metadata")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        return [r.ci_sys_id for r in ReconcilerStore(conn, md).apply_splits() if r.outcome == "split"]


def apply_pending_creates() -> list[str]:
    """Uzlaştırıcıyı bir tur çalıştırır (elle oluşturma istekleri); sonuç türlerini döner (U6.1)."""
    md = load_metadata(REPO / "metadata")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        return [r.outcome for r in ReconcilerStore(conn, md).apply_manual_creates()]


def apply_pending_exceptions() -> list[str]:
    """Uzlaştırıcıyı bir tur çalıştırır (kural istisnaları: uygulama, geri alma, süre dolumu; K1.3)."""
    md = load_metadata(REPO / "metadata")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        return [r.outcome for r in ReconcilerStore(conn, md).apply_exceptions()]


def apply_pending_reference() -> list[str]:
    """Uzlaştırıcıyı bir tur çalıştırır (referans verisi istekleri, ADR-0090); sonuç notlarını döner."""
    md = load_metadata(REPO / "metadata")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        return [r.summary for r in ReconcilerStore(conn, md).apply_reference_edits()]


def apply_pending_relations() -> list[str]:
    """Uzlaştırıcıyı bir tur çalıştırır (elle ilişki istekleri); sonuç türlerini döner (U6.2)."""
    md = load_metadata(REPO / "metadata")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        return [r.outcome for r in ReconcilerStore(conn, md).apply_manual_relations()]


def make_ci() -> tuple[str, str]:
    """Tek keşif kaydından oluşan, testin kendine ait CI'ı. Döner: (sys_id, ad)."""
    md = load_metadata(REPO / "metadata")
    tag = uuid.uuid4().hex[:8]
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        store = ReconcilerStore(conn, md)
        run = store.start_run(uuid.uuid4(), "BMC")
        ci = store.apply(IngestRecord(data_source="BMC", run_id=run, source_key=f"ed-{tag}",
                                      class_hint="cmdb_ci_linux_server", observed_at=datetime.now(UTC),
                                      attributes={"name": f"ed-{tag}", "serial_number": f"CZE{tag}", "os": "RHEL 9.4"}))
    return ci.ci_sys_id, f"ed-{tag}"


def apply_pending_edits() -> list[str]:
    """Uzlaştırıcıyı bir tur çalıştırır (elle düzenleme istekleri); sonuç notlarını döner."""
    md = load_metadata(REPO / "metadata")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        return [r.summary for r in ReconcilerStore(conn, md).apply_manual_edits()]


def make_sn_pair(*, same_serial: bool) -> tuple[str, str, str]:
    """İki ServiceNow ilk yükleme kaydı, aynı ad. ``same_serial``: aynı seri (kesin mükerrer) veya farklı seri
    (ad çakışması). Döner: (sys_id_a, sys_id_b, ad)."""
    md = load_metadata(REPO / "metadata")
    tag = uuid.uuid4().hex[:8]
    a, b = uuid.uuid4().hex, uuid.uuid4().hex
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        store = ReconcilerStore(conn, md)
        sn = store.start_run(uuid.uuid4(), "ServiceNow")
        for sid, serial in ((a, f"CZP{tag}A"), (b, f"CZP{tag}{'A' if same_serial else 'B'}")):
            store.import_record(IngestRecord(data_source="ServiceNow", run_id=sn, source_key=sid,
                                             class_hint="cmdb_ci_linux_server", observed_at=datetime.now(UTC),
                                             attributes={"name": f"pair-{tag}", "serial_number": serial}), sid)
    return a, b, f"pair-{tag}"


def make_owned_ci(user_name: str | None, *, used_for: str = "Production", cls: str = "cmdb_ci_linux_server",
                  **extra: str) -> tuple[str, str, str | None]:
    """Sorumlusu ``user_name`` olan (None: sahipsiz) testin kendine ait CI'ı; ITSM rolü sahibi yazar (U6.4).
    Kullanıcı ``ref.sys_user``'da yoksa açılır. Döner: (CI sys_id, ad, sys_user sys_id)."""
    md = load_metadata(REPO / "metadata")
    tag = uuid.uuid4().hex[:8]
    user = None
    with psycopg.connect(autocommit=True) as conn:
        if user_name:
            conn.execute("INSERT INTO ref.sys_user (sys_id, user_name, name, source) VALUES (%s, %s, %s, 'evren') "
                         "ON CONFLICT DO NOTHING", (uuid.uuid4().hex, user_name, user_name.replace("-", " ").title()))
            (user,) = conn.execute("SELECT sys_id FROM ref.sys_user WHERE lower(user_name) = lower(%s)",
                                   (user_name,)).fetchone()
        conn.execute("SET ROLE evren_app_reconciler")
        store = ReconcilerStore(conn, md)
        run = store.start_run(uuid.uuid4(), "ServiceNow")
        attrs = {"name": f"onay-{tag}", "serial_number": f"CZO{tag}", "used_for": used_for, **extra}
        if user:
            attrs["owned_by"] = user
        ci = store.apply(IngestRecord(data_source="ServiceNow", run_id=run, source_key=f"onay-{tag}", class_hint=cls,
                                      observed_at=datetime.now(UTC), attributes=attrs))
    return ci.ci_sys_id, f"onay-{tag}", user


def apply_pending_attestations() -> list[str]:
    """Uzlaştırıcıyı bir tur çalıştırır (sahiplik onayı istekleri); sonuç türlerini döner (U6.4)."""
    md = load_metadata(REPO / "metadata")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        return [r.outcome for r in ReconcilerStore(conn, md).apply_attestations()]


def make_stale_case(stage: str = "candidate", days: int = 50) -> tuple[str, str, str]:
    """Testin kendine ait CI'ı ve onun için açık eskime önerisi (U7.1). Öneri sahip rolüyle eklenir (uzlaştırıcının
    yazacağı satırın aynısı); CI'ın keşif kaydı ``active`` olduğu için uzlaştırıcı emekliye ayırmayı reddeder.
    Döner: (CI sys_id, ad, öneri sys_id)."""
    ci, name = make_ci()
    seen = datetime.now(UTC).replace(microsecond=0) - timedelta(days=days)
    with psycopg.connect(autocommit=True) as conn:
        (case,) = conn.execute(
            """INSERT INTO insight.staleness_case (ci_sys_id, stage, rule_class, last_seen, observations)
               VALUES (%s, %s, 'cmdb_ci_hardware', %s, %s) RETURNING sys_id""",
            (ci, stage, seen, Jsonb([{"data_source": "BMC", "last_seen": seen.isoformat(), "status": "missing",
                                      "source_ok": True}]))).fetchone()
    return ci, name, case


def apply_pending_retirements() -> list[str]:
    """Uzlaştırıcıyı bir tur çalıştırır (eskime kararları); sonuç türlerini döner (U7.1)."""
    md = load_metadata(REPO / "metadata")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        return [r.outcome for r in ReconcilerStore(conn, md).apply_retirements()]


def make_dependent_pair() -> tuple[str, str, str]:
    """Testin kendine ait sunucusu ve ona bağlı ağ adaptörü (U7.2, ADR-0029; keşif kaynağı, tek çalışma).
    Döner: (sunucu sys_id, adaptör sys_id, sunucu adı)."""
    from evren_core.envelope import ParentRef
    md = load_metadata(REPO / "metadata")
    tag = uuid.uuid4().hex[:8]
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        store = ReconcilerStore(conn, md)
        run = store.start_run(uuid.uuid4(), "BMC")
        now = datetime.now(UTC)
        host = store.apply(IngestRecord(data_source="BMC", run_id=run, source_key=f"dp-{tag}", observed_at=now,
                                        class_hint="cmdb_ci_linux_server",
                                        attributes={"name": f"dp-{tag}", "serial_number": f"CZD{tag}"}))
        nic = store.apply(IngestRecord(data_source="BMC", run_id=run, source_key=f"dp-{tag}/eth0", observed_at=now,
                                       class_hint="cmdb_ci_network_adapter", parent=ParentRef(source_key=f"dp-{tag}"),
                                       attributes={"name": "eth0", "mac_address": f"02:00:{tag[:2]}:{tag[2:4]}:"
                                                                                   f"{tag[4:6]}:{tag[6:8]}"}))
    return host.ci_sys_id, nic.ci_sys_id, f"dp-{tag}"


def make_service_chain() -> dict[str, str]:
    """Testin kendine ait CSDM zinciri (U7.3, ADR-0030), ServiceNow kayıtları gibi (sys_id korunur):
    iş uygulaması —Consumes→ uygulama hizmeti —Depends on→ sunucu; iş hizmeti —Depends on→ uygulama hizmeti; döngü için
    sunucu —Depends on→ iş uygulaması. Döner: ad → sys_id."""
    from evren_core.envelope import RelationRef
    md = load_metadata(REPO / "metadata")
    ids = {k: uuid.uuid4().hex for k in ("server", "app_service", "business_app", "business_service")}
    tag = ids["server"][:6]
    rel = lambda t, target: RelationRef(type=t, direction="parent", target_source_key=ids[target])  # noqa: E731
    spec = [
        ("server", "cmdb_ci_linux_server", {"name": f"etki-srv-{tag}", "serial_number": f"ETK{tag}",
                                            "used_for": "Production"}, [rel("Depends on::Used by", "business_app")]),
        ("app_service", "cmdb_ci_service_auto", {"name": f"etki-hizmet-{tag}", "used_for": "Production"},
         [rel("Depends on::Used by", "server")]),
        ("business_app", "cmdb_ci_business_app", {"name": f"etki-uygulama-{tag}"},
         [rel("Consumes::Consumed by", "app_service")]),
        ("business_service", "cmdb_ci_service_business", {"name": f"etki-is-{tag}"},
         [rel("Depends on::Used by", "app_service")]),
    ]
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        store = ReconcilerStore(conn, md)
        run = store.start_run(uuid.uuid4(), "ServiceNow")
        now = datetime.now(UTC)
        for key, cls, attrs, rels in spec:
            store.apply(IngestRecord(data_source="ServiceNow", run_id=run, source_key=ids[key], class_hint=cls,
                                     observed_at=now, attributes=attrs, relations=rels))
        store.finish_run(run)
    return ids


def make_history_ci(gap: float = 0.0) -> dict:
    """Geçmişi olan CI (U7.4, F1-19, ADR-0031), gerçek uzlaştırıcıyla iki an:

    * önce: web (RHEL 8) —Depends on→ db (BMC bildirir) ve —Depends on→ lb (elle girilmiş);
    * ``between`` anı;
    * sonra: web RHEL 9'a geçer, BMC web —Depends on→ cache bildirir, elle girilmiş lb ilişkisi kaldırılır.

    ``gap``: ``between`` anının iki yanında saniye cinsinden boşluk (tarayıcıdaki saniye hassasiyetli seçim için).
    Döner: ad → sys_id ve ``between`` (datetime)."""
    import time

    from evren_core.envelope import RelationRef
    md = load_metadata(REPO / "metadata")
    tag = uuid.uuid4().hex[:6].upper()
    dep = "Depends on::Used by"
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        store = ReconcilerStore(conn, md)

        def run(os_name: str, deps: list[str]) -> dict[str, str]:
            rid = store.start_run(uuid.uuid4(), "BMC")
            out = {}
            for k in ("web", "db", "lb", "cache"):
                attrs = {"name": f"gecmis-{tag.lower()}-{k}", "serial_number": f"HST{tag}{k.upper()}"}
                rels = []
                if k == "web":
                    attrs["os"] = os_name
                    rels = [RelationRef(type=dep, direction="parent", target_source_key=f"hist-{tag}-{d}") for d in deps]
                out[k] = store.apply(IngestRecord(data_source="BMC", run_id=rid, source_key=f"hist-{tag}-{k}",
                                                  class_hint="cmdb_ci_linux_server", observed_at=datetime.now(UTC),
                                                  attributes=attrs, relations=rels)).ci_sys_id
            store.finish_run(rid)
            return out

        def manual(action: str, ci: str, target: str) -> None:
            conn.execute("RESET ROLE")
            conn.execute("""INSERT INTO ingest.manual_relation (ci_sys_id, target_sys_id, type, direction, action,
                                                                requested_by)
                            VALUES (%s, %s, %s, 'parent', %s, 'gecmis-testi')""", (ci, target, dep, action))
            conn.execute("SET ROLE evren_app_reconciler")
            store.apply_manual_relations()

        ids = run("RHEL 8", ["db"])
        manual("add", ids["web"], ids["lb"])
        time.sleep(gap)
        between = conn.execute("SELECT clock_timestamp()").fetchone()[0]
        time.sleep(gap)
        run("RHEL 9", ["db", "cache"])
        manual("remove", ids["web"], ids["lb"])
    return {**ids, "between": between}


#: Sentetik arşiv ufku (ADR-0058): bu andan önceki CI değişiklikleri "arşivde" sayılır
ARCHIVE_HORIZON = datetime(2001, 1, 1, tzinfo=UTC)


def ensure_archive_horizon() -> datetime:
    """Paylaşılan test veritabanında sentetik arşiv ufku: arşiv ve kaldırma kayıtları salt eklemedir, bu yüzden bir
    kez yazılır; sonraki testlerin anları (hepsi 2001 sonrası) etkilenmez."""
    start = datetime(2000, 12, 1, tzinfo=UTC)
    with psycopg.connect(autocommit=True) as c:
        if c.execute("SELECT 1 FROM audit.history_purge WHERE tbl = 'audit.ci_change' AND period_end = %s",
                     (ARCHIVE_HORIZON,)).fetchone():
            return ARCHIVE_HORIZON
        (aid,), = c.execute("""INSERT INTO ops.history_archive (kind, status, tbl, period_start, period_end, row_count,
                                                                 actor, details)
                               VALUES ('archive', 'ok', 'audit.ci_change', %s, %s, 0, 'test:ufuk', %s) RETURNING id""",
                            (start, ARCHIVE_HORIZON, Jsonb({"synthetic": True}))).fetchall()
        c.execute("""INSERT INTO audit.history_purge (tbl, period_start, period_end, row_count, archive, method,
                                                      purged_by)
                     VALUES ('audit.ci_change', %s, %s, 0, %s, 'delete', 'test:ufuk')""", (start, ARCHIVE_HORIZON, aid))
    return ARCHIVE_HORIZON


def make_duplicate_pair() -> tuple[str, str, str]:
    """Mükerrer CI senaryosu (D1.2b): keşif kaydı (seri ve işletim sistemiyle) ve sanallaştırma kaydı (başka adla, serisiz,
    bellekle) iki ayrı CI açar; ikisi aynı dış kimliği paylaşır (mükerrer adayı). Döner: (ana, mükerrer, etiket)."""
    md = load_metadata(REPO / "metadata")
    tag = uuid.uuid4().hex[:8]
    now = datetime.now(UTC)
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        store = ReconcilerStore(conn, md)
        bmc = store.start_run(uuid.uuid4(), "BMC")
        main = store.apply(IngestRecord(data_source="BMC", run_id=bmc, source_key=f"dp-b-{tag}",
                                        class_hint="cmdb_ci_linux_server", observed_at=now,
                                        attributes={"name": f"dp-{tag}", "serial_number": f"DP{tag}",
                                                    "os": "RHEL 9.4"})).ci_sys_id
        vc = store.start_run(uuid.uuid4(), "vCenter")
        dup = store.apply(IngestRecord(data_source="vCenter", run_id=vc, source_key=f"dp-v-{tag}",
                                       class_hint="cmdb_ci_linux_server", observed_at=now + timedelta(seconds=1),
                                       attributes={"name": f"dp-{tag}-eski", "ram": 8192})).ci_sys_id
        assert main != dup
        conn.execute("RESET ROLE")
        conn.execute("""INSERT INTO ingest.identity_key (key_type, family, value, ci_sys_id)
                        SELECT 'ext', p.family, %s, p.ci_sys_id FROM ingest.identity_profile p
                         WHERE p.ci_sys_id IN (%s, %s)""", (f"ortak-{tag}", main, dup))
    return main, dup, tag


def apply_pending_merges() -> list[str]:
    """Uzlaştırıcıyı bir tur çalıştırır (mükerrer birleştirme ve geri alma istekleri, D1.2b); sonuç türlerini döner."""
    md = load_metadata(REPO / "metadata")
    with psycopg.connect(autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        return [r.outcome for r in ReconcilerStore(conn, md).apply_merges()]


def make_baseline_estate() -> dict:
    """Taban çizgisi (B1, ADR-0104): bsl-ui-<etiket>-web ve -db (BMC, gerçek uzlaştırıcı; web RHEL 8 ve web → db).
    Döner: ``tag``, ``ids`` ve sonradan web'i RHEL 9'a geçiren ``change()``."""
    from evren_core.envelope import RelationRef
    md = load_metadata(REPO / "metadata")
    tag = uuid.uuid4().hex[:6]

    def run(os_name: str) -> dict[str, str]:
        with psycopg.connect(autocommit=True) as conn:
            conn.execute("SET ROLE evren_app_reconciler")
            store = ReconcilerStore(conn, md)
            rid = store.start_run(uuid.uuid4(), "BMC")
            out = {}
            for k in ("db", "web"):
                attrs = {"name": f"bsl-ui-{tag}-{k}", "serial_number": f"BSLUI{tag.upper()}{k.upper()}"}
                rels = []
                if k == "web":
                    attrs["os"] = os_name
                    rels = [RelationRef(type="Depends on::Used by", direction="parent", target_source_key=f"bsl-ui-{tag}-db")]
                out[k] = store.apply(IngestRecord(data_source="BMC", run_id=rid, source_key=f"bsl-ui-{tag}-{k}",
                                                  class_hint="cmdb_ci_linux_server", observed_at=datetime.now(UTC),
                                                  attributes=attrs, relations=rels)).ci_sys_id
            store.finish_run(rid)
            return out

    ids = run("RHEL 8")
    return {"tag": tag, "ids": ids, "change": lambda: run("RHEL 9")}
