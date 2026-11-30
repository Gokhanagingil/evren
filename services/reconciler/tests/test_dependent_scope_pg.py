"""Bağımlı CI kapsamı (S1.3, F1-23, ADR-0050) — gerçek uzlaştırıcı ve PostgreSQL, en az yetkili rol.

* Keşif kaynağının çalışan yazılımı ve yerel dosya sistemleri, gerçek eşleme dosyalarıyla, sunucunun bağımlı CI'ları
  olur ("Runs on" ilişkisi, ``computer`` alanı). Sürüm yükseltmesi yeni CI açmaz.
* Kubernetes: aynı ad alanında aynı adlı Deployment ve Service, aynı adlı düğüm ve ad alanı ayrı CI'dır (sınıf başına
  anahtar); bileşenin ana CI'ı ilişkinin ebeveyni olan kümedir (IRE yükü).
* Ana kayıt ayrılınca (split) bağımlıları yeni ana CI'a taşınır: yalnızca bu kaynağın desteklediği bağımlı bütün olarak
  (sys_id korunur), başka kaynağın da desteklediği bağımlıda yalnızca kayıt; zincir (örnek → veritabanı) izler. Yeni
  ana CI'da aynı bağımlı varsa kayıt ona bağlanır.

Veriler sentetiktir; gerçek kaynak kabulü değildir (U10).
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

from test_dependent_identity_pg import NOW, fetch, rec
from test_split_pg import _request

from evren_core.connectors.runtime import load_mappings
from evren_core.ire_inbound import parse_payload
from evren_reconciler import ReconcilerStore

REPO = Path(__file__).resolve().parents[3]


def link_of(conn, ds: str, key: str) -> str | None:
    rows = fetch(conn, "SELECT ci_sys_id FROM ingest.identity_link WHERE data_source = %s AND source_key = %s AND active",
                 ds, key)
    return rows[0][0] if rows else None


def relation(conn, parent: str, child: str, rel_type: str) -> bool:
    return bool(fetch(conn, """SELECT 1 FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                                WHERE r.parent = %s AND r.child = %s AND t.name = %s""", parent, child, rel_type))


def discovery_records(tag: str, run: uuid.UUID) -> list:
    """Örnek BMC düğümleri gerçek eşleme dosyalarından geçer; anahtar, ad ve seri her test için tekil."""
    doc = json.loads((REPO / "connectors/bmc_discovery/samples/hosts.json").read_text(encoding="utf-8"))
    mappings = load_mappings(REPO / "connectors/bmc_discovery", "BMC")
    out = []
    for kind, rows in (("SoftwareInstance", doc["software"]), ("Host", doc["hosts"]),
                       ("FileSystem", doc["file_systems"])):  # yazılım ana Host'tan önce: çalışma sonunda çözülür
        for row in rows:
            raw = {**row, "_kind": kind, "key": f"{tag}-{row['key']}"}
            if "host_key" in raw:
                raw["host_key"] = [f"{tag}-{k}" for k in raw["host_key"]]
            if kind == "Host":
                raw.update(hostname=f"{row['hostname']}-{tag}", name=f"{row['name']}-{tag}", local_fqdn=None,
                           serial=f"{tag}-{row['serial'][-12:]}", uuid=str(uuid.uuid4()), ip_addrs=[], mac_addrs=[])
            for m in mappings:
                if (r := m.apply(raw, run_id=run, observed_at=NOW)) is not None:
                    out.append(r)
    return out


def test_discovery_software_and_file_systems_become_dependents_of_the_server(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    run = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    recs = discovery_records(tag, run)
    outcomes = [store.apply(r) for r in recs]
    assert sum(o.outcome == "deferred" for o in outcomes) == 4  # yazılım, ana Host'tan önce geldi
    store.finish_run(run)
    by_name = {r.attributes["name"]: r for r in recs}
    app_host = link_of(as_reconciler, "BMC", by_name[f"ist-app-02-{tag}"].source_key)
    db_host = link_of(as_reconciler, "BMC", by_name[f"ank-db-14-{tag}"].source_key)
    assert app_host and db_host and app_host != db_host

    # Çalışan yazılım: sınıf ürün tipinden, ana CI ile "Runs on" (yazılım ebeveyn), aynı tipte iki örnek iki CI
    sw = {n: link_of(as_reconciler, "BMC", by_name[n].source_key) for n in (
        "Apache Tomcat Application Server", "Apache HTTPD Webserver", "Oracle Database Server ORCLPRD",
        "Oracle Database Server ORCLRPT")}
    assert all(sw.values()) and len(set(sw.values())) == 4
    classes = dict(fetch(as_reconciler, "SELECT sys_id, sys_class_name FROM cmdb.cmdb_ci WHERE sys_id = ANY(%s::bpchar[])",
                         list(sw.values())))
    assert classes[sw["Apache Tomcat Application Server"]] == "cmdb_ci_app_server_tomcat"
    assert classes[sw["Oracle Database Server ORCLPRD"]] == "cmdb_ci_db_ora_instance"
    assert relation(as_reconciler, sw["Apache Tomcat Application Server"], app_host, "Runs on::Runs")
    assert relation(as_reconciler, sw["Oracle Database Server ORCLRPT"], db_host, "Runs on::Runs")
    # Dosya sistemi: "computer" alanı ana CI, bağlama noktası yerel anahtar; uzak NFS bağlaması alınmadı
    fs = fetch(as_reconciler, """SELECT c.class_attributes->>'computer', c.class_attributes->>'mount_point',
                                        c.class_attributes->>'capacity'
                                   FROM ingest.identity_link l JOIN cmdb.cmdb_ci c ON c.sys_id = l.ci_sys_id
                                  WHERE l.data_source = 'BMC' AND l.active AND l.source_key LIKE %s
                                    AND c.sys_class_name = 'cmdb_ci_file_system' ORDER BY 1, 2""", f"{tag}-%")
    assert sorted(fs) == sorted([(app_host, "/", "51175"), (app_host, "/data", "204700"), (db_host, "/", "51175"),
                                 (db_host, "/u01", "512000")])
    # Yerel anahtarlar küresel dizine girmez, ana CI bağlamında saklanır
    deps = list(sw.values())
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.identity_key WHERE ci_sys_id = ANY(%s::bpchar[])",
                 deps)[0][0] == 0
    assert {r[0] for r in fetch(as_reconciler, "SELECT parent_ci_sys_id FROM ingest.dependent_key "
                                               "WHERE ci_sys_id = ANY(%s::bpchar[])", deps)} == {app_host, db_host}

    # İkinci çalışma: Tomcat yükseltildi — aynı CI, yeni sürüm; yeni CI açılmaz
    run2 = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    again = [r.model_copy(update={"run_id": run2, "attributes": {**r.attributes, "version": "9.0.95"}})
             if r.attributes.get("name") == "Apache Tomcat Application Server" else r.model_copy(update={"run_id": run2})
             for r in discovery_records(tag, run2)]
    res = [store.apply(r) for r in again]
    store.finish_run(run2)
    assert not any(o.outcome == "new" for o in res)
    tomcat = sw["Apache Tomcat Application Server"]
    assert link_of(as_reconciler, "BMC", by_name["Apache Tomcat Application Server"].source_key) == tomcat
    assert fetch(as_reconciler, "SELECT class_attributes->>'version' FROM cmdb.cmdb_ci WHERE sys_id = %s",
                 tomcat)[0][0] == "9.0.95"


def test_kubernetes_kinds_with_the_same_name_are_separate_cis(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]

    def item(cls, key, **values):
        return {"className": cls, "values": values, "sys_object_source_info": {"source_native_key": f"{tag}/{key}"}}

    items = [item("cmdb_ci_kubernetes_cluster", "c", name=f"prod-k8s-{tag}"),
             item("cmdb_ci_kubernetes_namespace", "ns/odeme", name="odeme"),
             item("cmdb_ci_kubernetes_namespace", "ns/w1", name="w1"),
             item("cmdb_ci_kubernetes_node", "node/w1", name="w1"),
             item("cmdb_ci_kubernetes_deployment", "deploy/odeme/web", name="web", namespace="odeme"),
             item("cmdb_ci_kubernetes_service", "svc/odeme/web", name="web", namespace="odeme")]
    doc = {"items": items, "relations": [{"parent": 0, "child": i, "type": "Contains::Contained by"}
                                         for i in range(1, len(items))]}
    cis = []
    for _ in range(2):  # ikinci çalışma aynı CI'ları bulur
        run = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
        parsed = parse_payload(doc, md=metadata, data_source="BMC", run_id=run, now=NOW, max_items=50)
        res = [store.apply(r) for r in reversed(parsed.records)]  # bileşenler kümeden önce: çalışma sonunda çözülür
        store.finish_run(run)
        assert not any(o.outcome in ("insufficient", "review") for o in res)
        cis.append([link_of(as_reconciler, "BMC", i["sys_object_source_info"]["source_native_key"]) for i in items])
    first, second = cis
    assert first == second and all(first) and len(set(first)) == 6  # aynı ad: Deployment ≠ Service, düğüm ≠ ad alanı
    cluster = first[0]
    for ci in first[1:]:
        assert relation(as_reconciler, cluster, ci, "Contains::Contained by")  # küme ebeveyn
    assert {r[0] for r in fetch(as_reconciler, "SELECT family FROM ingest.dependent_key WHERE ci_sys_id = ANY(%s::bpchar[])",
                                first[1:])} == {"cmdb_ci_kubernetes_namespace", "cmdb_ci_kubernetes_node",
                                                "cmdb_ci_kubernetes_deployment", "cmdb_ci_kubernetes_service"}


def _merged_world(store: ReconcilerStore, tag: str) -> dict[str, str]:
    """Keşifin Host kaydı yanlışlıkla sanallaştırmanın CI'ına birleşmiş; izleme aynı CI'ı ayrıca biliyor.

    Keşif: Tomcat, Oracle örneği ve onun veritabanı, "/" dosya sistemi. İzleme: aynı sunucuda Tomcat ve Oracle örneği
    (bu iki bağımlıyı iki kaynak destekler)."""
    serial = f"CZ{tag.upper()}"
    keys = {}
    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    keys["A"] = store.apply(rec("vCenter", f"vm-{tag}", vc, "cmdb_ci_linux_server", name=f"srv-{tag}",
                                serial_number=serial)).ci_sys_id
    store.finish_run(vc)
    b = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    h = f"h-{tag}"
    assert store.apply(rec("BMC", h, b, "cmdb_ci_linux_server", name=f"srv-{tag}", serial_number=serial)
                       ).ci_sys_id == keys["A"]
    keys["tomcat"] = store.apply(rec("BMC", f"{h}/si/tomcat", b, "cmdb_ci_app_server_tomcat", parent=h,
                                     name="Apache Tomcat Application Server")).ci_sys_id
    keys["ora"] = store.apply(rec("BMC", f"{h}/si/ora", b, "cmdb_ci_db_ora_instance", parent=h,
                                  name="Oracle Database Server ORCL")).ci_sys_id
    keys["db"] = store.apply(rec("BMC", f"{h}/db/odeme", b, "cmdb_ci_database", parent=f"{h}/si/ora",
                                 name="ODEME")).ci_sys_id
    keys["fs"] = store.apply(rec("BMC", f"{h}/fs/root", b, "cmdb_ci_file_system", parent=h, name="/",
                                 mount_point="/", file_system="xfs")).ci_sys_id
    store.finish_run(b)
    z = store.start_run(uuid.uuid4(), "Zabbix", started_at=NOW)
    zh = f"z-{tag}"
    assert store.apply(rec("Zabbix", zh, z, "cmdb_ci_linux_server", name=f"srv-{tag}", serial_number=serial)
                       ).ci_sys_id == keys["A"]
    assert store.apply(rec("Zabbix", f"{zh}/app/tomcat", z, "cmdb_ci_appl", parent=zh,
                           name="Apache Tomcat Application Server")).ci_sys_id == keys["tomcat"]
    assert store.apply(rec("Zabbix", f"{zh}/app/ora", z, "cmdb_ci_db_instance", parent=zh,
                           name="Oracle Database Server ORCL")).ci_sys_id == keys["ora"]
    store.finish_run(z)
    assert all(keys.values()) and len(set(keys.values())) == 5
    return keys


def test_split_moves_dependents_with_their_parent(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    k = _merged_world(store, tag)
    h = f"h-{tag}"
    link = fetch(as_reconciler, "SELECT sys_id FROM ingest.identity_link WHERE data_source = 'BMC' AND source_key = %s "
                                "AND active", h)[0][0]
    req = _request(as_reconciler, link, k["A"], "BMC", h, by="analist@kurum")
    [result] = store.apply_splits()
    assert result.outcome == "split"
    b = result.ci_sys_id
    note = fetch(as_reconciler, "SELECT result_note FROM ingest.split_request WHERE sys_id = %s", req)[0][0]
    assert "4 bağımlı kayıt" in note

    # Yalnızca keşfin desteklediği dosya sistemi bütün olarak taşındı: sys_id aynı, computer yeni ana CI
    assert link_of(as_reconciler, "BMC", f"{h}/fs/root") == k["fs"]
    assert fetch(as_reconciler, "SELECT class_attributes->>'computer' FROM cmdb.cmdb_ci WHERE sys_id = %s",
                 k["fs"])[0][0] == b
    assert fetch(as_reconciler, "SELECT parent_ci_sys_id FROM ingest.dependent_key WHERE ci_sys_id = %s",
                 k["fs"]) == [(b,)]

    # İki kaynağın desteklediği Tomcat asıl sunucuda kalır; keşfin kaydı yeni ana CI'da yeni bağımlıya bağlandı
    tomcat_b = link_of(as_reconciler, "BMC", f"{h}/si/tomcat")
    assert tomcat_b not in (None, k["tomcat"])
    assert link_of(as_reconciler, "Zabbix", f"z-{tag}/app/tomcat") == k["tomcat"]
    assert relation(as_reconciler, tomcat_b, b, "Runs on::Runs")
    assert relation(as_reconciler, k["tomcat"], k["A"], "Runs on::Runs")  # izleme hâlâ bildiriyor
    hist = fetch(as_reconciler, """SELECT active, method, decided_by, end_reason FROM ingest.identity_link
                                    WHERE data_source = 'BMC' AND source_key = %s ORDER BY decided_at, active""",
                 f"{h}/si/tomcat")
    assert hist[0][0] is False and hist[0][3].startswith("ana CI ayrıldı")
    assert hist[-1][:3] == (True, "split", "analist@kurum")
    assert fetch(as_reconciler, "SELECT class_attributes->>'version' IS NULL, name FROM cmdb.cmdb_ci WHERE sys_id = %s",
                 tomcat_b)[0][1] == "Apache Tomcat Application Server"

    # Zincir: Oracle örneği yeni bağımlıya geçti; yalnızca keşfin bildirdiği veritabanı onunla birlikte (sys_id aynı)
    ora_b = link_of(as_reconciler, "BMC", f"{h}/si/ora")
    assert ora_b not in (None, k["ora"]) and link_of(as_reconciler, "Zabbix", f"z-{tag}/app/ora") == k["ora"]
    assert link_of(as_reconciler, "BMC", f"{h}/db/odeme") == k["db"]
    assert fetch(as_reconciler, "SELECT parent_ci_sys_id FROM ingest.dependent_key WHERE ci_sys_id = %s",
                 k["db"]) == [(ora_b,)]
    assert relation(as_reconciler, ora_b, k["db"], "Contains::Contained by")

    # Sonraki keşif çalışması (içerik aynı) bağımlıları yerinde bulur; yeni CI açılmaz
    run = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    again = [store.apply(rec("BMC", h, run, "cmdb_ci_linux_server", name=f"srv-{tag}", serial_number=f"CZ{tag.upper()}")),
             store.apply(rec("BMC", f"{h}/si/tomcat", run, "cmdb_ci_app_server_tomcat", parent=h,
                             name="Apache Tomcat Application Server")),
             store.apply(rec("BMC", f"{h}/fs/root", run, "cmdb_ci_file_system", parent=h, name="/", mount_point="/",
                             file_system="xfs"))]
    store.finish_run(run)
    assert [o.ci_sys_id for o in again] == [b, tomcat_b, k["fs"]] and not any(o.outcome == "new" for o in again)


def test_split_into_a_ci_that_already_has_the_dependent_links_to_it(as_reconciler, metadata):
    """Hedef CI'da aynı bağlama noktalı dosya sistemi varsa ikisi aynı nesnedir: kayıt ona bağlanır; kaynağı kalmayan
    eski bağımlı silinmez, son değerleriyle kalır (eskime kuralı emekliye önerir)."""
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    tag = uuid.uuid4().hex[:6]
    k = _merged_world(store, tag)
    z = store.start_run(uuid.uuid4(), "Zabbix", started_at=NOW)
    target = store.apply(rec("Zabbix", f"t-{tag}", z, "cmdb_ci_linux_server", name=f"hedef-{tag}",
                             serial_number=f"TG{tag.upper()}")).ci_sys_id
    fs_t = store.apply(rec("Zabbix", f"t-{tag}/fs/root", z, "cmdb_ci_file_system", parent=f"t-{tag}", name="/",
                           mount_point="/")).ci_sys_id
    store.finish_run(z)
    h = f"h-{tag}"
    link = fetch(as_reconciler, "SELECT sys_id FROM ingest.identity_link WHERE data_source = 'BMC' AND source_key = %s "
                                "AND active", h)[0][0]
    _request(as_reconciler, link, k["A"], "BMC", h, target=target)
    [result] = store.apply_splits()
    assert (result.outcome, result.ci_sys_id) == ("split", target)
    assert link_of(as_reconciler, "BMC", f"{h}/fs/root") == fs_t != k["fs"]
    assert fetch(as_reconciler, "SELECT count(*) FROM ingest.identity_link WHERE ci_sys_id = %s AND active",
                 k["fs"])[0][0] == 0
    assert fetch(as_reconciler, "SELECT name, class_attributes->>'computer' FROM cmdb.cmdb_ci WHERE sys_id = %s",
                 k["fs"]) == [("/", k["A"])]  # eski bağımlı son değerleriyle kalır
