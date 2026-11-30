#!/usr/bin/env python3
"""Ölçek ve yük testi (F1-20): sentetik sunucu ve ağ cihazı kaynak kayıtlarıyla gerçek hattın süreleri.

Ölçülenler:
- **İlk yükleme:** Kaynak başına bir çalışma; ServiceNow (ITSM, sys_id'li ilk yükleme), keşif, ağ, izleme, uç nokta
  güvenliği. Her kayıt gerçek uzlaştırıcıdan (``ReconcilerStore.apply``) geçer: kimlik çözümleme, uzlaştırma,
  denetim izi, outbox. Ölçü kayıt/sn ve sonuç dağılımıdır.
- **Günlük tekrar:** Değişmeyen çalışma (içerik özeti süzgeci) ve %5'i değişen çalışma.
- **Bağımlı CI (``--dependents N``, F1-23):** keşif kaynağı her sunucu için N bağımlı kayıt (çalışan yazılım ve yerel
  dosya sistemi) gönderir; birinci günün karışık akışında bir kısmı ana sunucusundan önce gelir ve çalışma sonunda
  çözülür. Bütünlük: her sunucuda N bağımlı CI, bekleyen bağımlı kayıt yok.
- **Çalışma kapanışı:** Devre kesici, görülmeyen kayıtların işaretlenmesi, ilişki çözümü.
- **API:** En sık ekranların uç noktaları (CI listesi, ad araması, sınıf süzgeci, CI ayrıntısı, kapsam dosyası, etki
  analizi, bulgular, kural merkezi etkisi). İstek içi gecikme p50/p95/en çok.
- **Görev çalışanı:** Kapsam politikası kuralının bütün sunucularda değerlendirilmesi (bulgu, öncelik, görev) ve
  CMDB sağlık ölçümü.

Kullanım (boş bir veritabanında; ``tools/migrate.py`` ve tohum uygulanmış):

    python tools/load_test.py --servers 40000 --network 100000 --report build/load-test.json
    python tools/load_test.py --servers 10000 --network 0 --dependents 8 --workers 4 --skip-api --skip-governance

Sentetik veridir; canlı entegrasyon kabulü değildir. Sonuç makineye bağlıdır: rapor makine bilgisini ve PostgreSQL
ayarlarını yazar.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import platform
import random
import statistics
import sys
import time
import uuid
import zlib
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from _bootstrap import REPO_ROOT, database_url

for _p in ("services/reconciler", "services/api", "services/governance"):
    if str(REPO_ROOT / _p) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / _p))

from evren_core.envelope import IngestRecord, LookupData, ParentRef  # noqa: E402
from evren_core.messaging import partition_key  # noqa: E402
from evren_core.metadata import load_metadata  # noqa: E402

NS = uuid.UUID("2f0b6d1e-9a7c-4c55-8a1e-00000000f120")
MARK = "lt"  # sentetik adların öneki: gerçek veriyle karışmaz


# ---------------------------------------------------------------------------------------------- sentetik kayıtlar
def _ip(prefix: int, i: int) -> str:
    return f"{prefix}.{(i >> 16) & 255}.{(i >> 8) & 255}.{i & 255 or 1}"


_SOFTWARE = ("cmdb_ci_app_server_tomcat", "cmdb_ci_db_ora_instance", "cmdb_ci_apache_web_server", "cmdb_ci_appl")


def dependent_records(i: int, n: int, run_id: uuid.UUID, now: datetime) -> list[IngestRecord]:
    """Keşifin ``bmc-{i}`` sunucusunda gördüğü n bağımlı kayıt: çiftler çalışan yazılım, tekler yerel dosya sistemi."""
    out = []
    for k in range(n):
        parent = ParentRef(source_key=f"bmc-{i}")
        if k % 2 == 0:
            out.append(IngestRecord(data_source="BMC", run_id=run_id, source_key=f"bmc-{i}/si/{k}", parent=parent,
                                    class_hint=_SOFTWARE[(k // 2) % len(_SOFTWARE)], observed_at=now,
                                    attributes={"name": f"Yük yazılımı {k}", "version": "1.0"}))
        else:
            out.append(IngestRecord(data_source="BMC", run_id=run_id, source_key=f"bmc-{i}/fs/{k}", parent=parent,
                                    class_hint="cmdb_ci_file_system", observed_at=now,
                                    attributes={"name": f"/yuk{k}", "mount_point": f"/yuk{k}", "file_system": "xfs",
                                                "capacity": 51200}))
    return out


def server_records(n: int, run: dict[str, uuid.UUID], now: datetime, *, changed: Callable[[int], bool] | None = None,
                   dependents: int = 0) -> dict[str, list[IngestRecord]]:
    """Sunucu başına kaynak kayıtları. ServiceNow %90, keşif %100 (+ ``dependents`` bağımlı kayıt), izleme %85, uç
    nokta güvenliği %90."""
    out: dict[str, list[IngestRecord]] = {"ServiceNow": [], "BMC": [], "Zabbix": [], "Defender": []}
    for i in range(n):
        name = f"{MARK}-srv-{i:05d}"
        fqdn = f"{name}.{MARK}.ornek.local"
        serial = f"LTS{i:07d}"
        linux = i % 5 < 3
        cls = "cmdb_ci_linux_server" if linux else "cmdb_ci_win_server"
        os_name = "Red Hat Enterprise Linux 9.4" if linux else "Microsoft Windows Server 2022 Standard"
        ip = _ip(10, i + 1)
        if i % 10 != 9:
            out["ServiceNow"].append(IngestRecord(
                data_source="ServiceNow", run_id=run["ServiceNow"], source_key=uuid.uuid5(NS, f"sn-srv-{i}").hex,
                class_hint=cls, observed_at=now,
                attributes={"name": name, "serial_number": serial, "used_for": "Production" if i % 10 < 7 else "Test",
                            "os": os_name}))
        ram = 16384 * (2 if changed and changed(i) else 1)
        out["BMC"].append(IngestRecord(
            data_source="BMC", run_id=run["BMC"], source_key=f"bmc-{i}", class_hint=cls, observed_at=now,
            attributes={"name": name, "fqdn": fqdn, "serial_number": serial,
                        "bios_uuid": str(uuid.uuid5(NS, f"bios-{i}")), "os": os_name, "cpu_count": 2, "ram": ram,
                        "ip_address": ip},
            lookup=LookupData(ip_addresses=[ip], serial_numbers=[serial])))
        out["BMC"].extend(dependent_records(i, dependents, run["BMC"], now))
        if i % 100 < 85:
            out["Zabbix"].append(IngestRecord(
                data_source="Zabbix", run_id=run["Zabbix"], source_key=f"zbx-srv-{i}", class_hint=cls, observed_at=now,
                attributes={"name": name, "ip_address": ip, **({"serial_number": serial} if i % 2 else {})},
                lookup=LookupData(ip_addresses=[ip])))
        if i % 100 < 90:
            out["Defender"].append(IngestRecord(
                data_source="Defender", run_id=run["Defender"], source_key=f"mde-{i}", class_hint=cls, observed_at=now,
                attributes={"name": name, "fqdn": fqdn, "os": os_name}, lookup=LookupData(ip_addresses=[ip])))
    return out


def network_records(n: int, run: dict[str, uuid.UUID], now: datetime) -> dict[str, list[IngestRecord]]:
    """Ağ cihazı başına kaynak kayıtları. ServiceNow %60, ağ keşfi %100, izleme %50."""
    out: dict[str, list[IngestRecord]] = {"ServiceNow": [], "NNMi": [], "Zabbix": []}
    for j in range(n):
        name = f"{MARK}-net-{j:06d}"
        serial = f"LTN{j:07d}"
        cls = "cmdb_ci_ip_switch" if j % 5 else "cmdb_ci_ip_router"
        ip = _ip(172, j + 1)
        if j % 5 < 3:
            out["ServiceNow"].append(IngestRecord(
                data_source="ServiceNow", run_id=run["ServiceNow"], source_key=uuid.uuid5(NS, f"sn-net-{j}").hex,
                class_hint=cls, observed_at=now, attributes={"name": name, "serial_number": serial}))
        out["NNMi"].append(IngestRecord(
            data_source="NNMi", run_id=run["NNMi"], source_key=f"nnm-{j}", class_hint=cls, observed_at=now,
            attributes={"name": name, "fqdn": f"{name}.net.{MARK}.local", "serial_number": serial, "ip_address": ip},
            lookup=LookupData(ip_addresses=[ip], serial_numbers=[serial])))
        if j % 2 == 0:
            out["Zabbix"].append(IngestRecord(
                data_source="Zabbix", run_id=run["Zabbix"], source_key=f"zbx-net-{j}", class_hint=cls, observed_at=now,
                attributes={"name": name, "ip_address": ip}, lookup=LookupData(ip_addresses=[ip])))
    return out


def interleave(streams: list[list[IngestRecord]], *, seed: int) -> list[IngestRecord]:
    """Bağlayıcılar aynı anda gönderir: akışlar rastgele karışır, her kaynağın kendi sırası korunur (bağlayıcı ana kaydı
    bağımlılarından önce gönderir). Aynı sunucuyu anlatan farklı kaynak kayıtları farklı çalışanlara düşer."""
    rng = random.Random(seed)  # noqa: S311 - sentetik akış sırası
    pos = [0] * len(streams)
    out: list[IngestRecord] = []
    left = [len(x) for x in streams]
    while any(left):
        k = rng.choices(range(len(streams)), weights=left)[0]
        out.append(streams[k][pos[k]])
        pos[k] += 1
        left[k] -= 1
    return out


# ---------------------------------------------------------------------------------------------- ölçüm yardımcıları
def _rate(n: int, seconds: float) -> float:
    return round(n / seconds, 1) if seconds > 0 else 0.0


def _latency(fn: Callable[[], Any], reps: int) -> dict[str, float]:
    times = []
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000)
    times.sort()
    return {"p50_ms": round(statistics.median(times), 1), "p95_ms": round(times[max(0, int(len(times) * 0.95) - 1)], 1),
            "max_ms": round(times[-1], 1), "n": reps}


def _batches(records: list[IngestRecord], size: int) -> Iterator[list[IngestRecord]]:
    for k in range(0, len(records), size):
        yield records[k:k + size]


# ---------------------------------------------------------------------------------------------- alım
_JOB: dict[str, Any] = {}  # çatallanan çalışanlara bellekten geçer (kayıtlar ve sözlük kopyalanmaz)


def _partition(rec: IngestRecord, n: int) -> int:
    """Kafka'daki gibi: aynı mesaj anahtarı hep aynı bölüme (ADR-0017); bağımlı kayıt ana kaydının bölümüne (ADR-0050)."""
    return zlib.crc32(partition_key(rec)) % n


def _apply_all(store: Any, records: list[IngestRecord], batch: int) -> tuple[Counter[str], int]:
    """Tüketicinin yaptığı gibi: toplu okuma tek işlemde, kayıt başına kayıt noktası; kilitlenme veya bağlantı
    hatasında toplu okuma geri alınır ve kayıt başına işlemle yeniden uygulanır."""
    outcomes: Counter[str] = Counter()
    retries = 0
    for chunk in _batches(records, max(batch, 1)):
        try:
            with store.conn.transaction():
                results = [(r.data_source, store.apply(r).outcome) for r in chunk]
        except psycopg.OperationalError:
            retries += 1
            results = [(r.data_source, store.apply(r).outcome) for r in chunk]
        outcomes.update(f"{ds}:{o}" for ds, o in results)
    return outcomes, retries


def _worker(idx: int, n: int, batch: int, queue: Any) -> None:
    from evren_reconciler import ReconcilerStore

    mine = [r for r in _JOB["records"] if _partition(r, n) == idx]
    with psycopg.connect(database_url(), autocommit=True) as conn:
        conn.execute("SET ROLE evren_app_reconciler")
        outcomes, retries = _apply_all(ReconcilerStore(conn, _JOB["md"]), mine, batch)
    queue.put((dict(outcomes), retries))


def ingest(store: Any, runs: list[tuple[str, uuid.UUID]], records: list[IngestRecord], now: datetime,
           progress: Callable[[str], None], *, batch: int, workers: int, label: str) -> dict[str, Any]:
    """Çalışmaları açar, kayıtları ``workers`` paralel çalışanla (bölüm başına bir tüketici gibi) uygular, kapatır."""
    for source, run_id in runs:
        store.start_run(run_id, source, started_at=now - timedelta(minutes=10))
    t0 = time.perf_counter()
    if workers <= 1:
        outcomes, retries = _apply_all(store, records, batch)
    else:
        _JOB["records"] = records
        ctx = multiprocessing.get_context("fork")
        queue = ctx.Queue()
        procs = [ctx.Process(target=_worker, args=(k, workers, batch, queue)) for k in range(workers)]
        for proc in procs:
            proc.start()
        results = [queue.get() for _ in procs]
        for proc in procs:
            proc.join()
            if proc.exitcode:
                raise RuntimeError(f"çalışan hata ile bitti (çıkış {proc.exitcode})")
        outcomes, retries = Counter(), 0
        for o, r in results:
            outcomes.update(o)
            retries += r
        _JOB.pop("records", None)
    apply_s = time.perf_counter() - t0
    t1 = time.perf_counter()
    breakers = {source: store.finish_run(run_id, finished_at=now).state.value for source, run_id in runs}
    finish_s = time.perf_counter() - t1
    by_source: dict[str, dict[str, int]] = {}
    for key, count in sorted(outcomes.items()):
        ds, outcome = key.split(":", 1)
        by_source.setdefault(ds, {})[outcome] = count
    progress(f"  {label}: {len(records)} kayıt, {apply_s:.1f} sn ({_rate(len(records), apply_s)} kayıt/sn), "
             f"{workers} çalışan, yeniden deneme {retries}")
    return {"phase": label, "records": len(records), "workers": workers, "apply_s": round(apply_s, 2),
            "rate": _rate(len(records), apply_s), "finish_s": round(finish_s, 2), "retries": retries,
            "breaker": breakers, "outcomes": by_source}


# ---------------------------------------------------------------------------------------------- aşamalar
def phase_ingest(conn: psycopg.Connection[Any], md: Any, servers: int, network: int, progress: Callable[[str], None],
                 *, batch: int, workers: int, dependents: int = 0) -> dict[str, Any]:
    """1) ServiceNow ilk yüklemesi (sys_id ile), 2) birinci gün: keşif, ağ, izleme ve uç nokta güvenliği aynı anda
    (kayıtları tek akışta karışık; aynı sunucuyu anlatan farklı kaynak kayıtları farklı çalışanlara düşer: eşzamanlı
    kimlik çözümlemesi sınanır), 3) günlük tekrar: izleme değişmeden, keşif %5 değişerek."""
    from evren_reconciler import ReconcilerStore

    _JOB["md"] = md
    now = datetime.now(UTC)
    store = ReconcilerStore(conn, md)
    runs = {s: uuid.uuid4() for s in ("ServiceNow", "BMC", "NNMi", "Zabbix", "Defender")}
    t0 = time.perf_counter()
    srv = server_records(servers, runs, now, dependents=dependents)
    net = network_records(network, runs, now)
    gen_s = time.perf_counter() - t0
    out: dict[str, Any] = {"generate_s": round(gen_s, 2)}
    sn = srv["ServiceNow"] + net["ServiceNow"]
    out["servicenow_import"] = ingest(store, [("ServiceNow", runs["ServiceNow"])], sn, now, progress, batch=batch,
                                      workers=workers, label="ServiceNow ilk yükleme")
    day1 = interleave([srv.get(s, []) + net.get(s, []) for s in ("BMC", "NNMi", "Zabbix", "Defender")], seed=20)
    out["day1_concurrent"] = ingest(store, [(s, runs[s]) for s in ("BMC", "NNMi", "Zabbix", "Defender")], day1, now,
                                    progress, batch=batch, workers=workers, label="Birinci gün (4 kaynak aynı anda)")
    later = now + timedelta(hours=1)
    rerun = {"Zabbix": uuid.uuid4(), "BMC": uuid.uuid4()}
    z = server_records(servers, {**runs, **rerun}, later)["Zabbix"] + network_records(network, {**runs, **rerun},
                                                                                       later)["Zabbix"]
    out["rerun_unchanged"] = ingest(store, [("Zabbix", rerun["Zabbix"])], z, later, progress, batch=batch,
                                    workers=workers, label="Tekrar: izleme, değişiklik yok")
    b = server_records(servers, {**runs, **rerun}, later, changed=lambda i: i % 20 == 0, dependents=dependents)["BMC"]
    out["rerun_changed_5pct"] = ingest(store, [("BMC", rerun["BMC"])], b, later, progress, batch=batch,
                                       workers=workers, label="Tekrar: keşif, %5 değişti")
    out["integrity"] = integrity(conn, servers, network, dependents)
    progress(f"  bütünlük: {out['integrity']}")
    return out


def integrity(conn: psycopg.Connection[Any], servers: int, network: int, dependents: int = 0) -> dict[str, Any]:
    """Paralel alımın doğruluk denetimi: her sentetik nesne tek CI (mükerrer yok), bekleyen kuyruk kaydı yok; bağımlı
    kayıtlarda her sunucuda ``dependents`` bağımlı CI ve ana kaydını bekleyen kayıt yok."""
    like = f"{MARK}-%"
    cis = conn.execute("SELECT count(*) FROM cmdb.cmdb_ci WHERE name LIKE %s", (like,)).fetchone()[0]
    dups = conn.execute("""SELECT count(*) FROM (SELECT name FROM cmdb.cmdb_ci WHERE name LIKE %s
                                                  GROUP BY name HAVING count(*) > 1) d""", (like,)).fetchone()[0]
    queued = conn.execute("""SELECT count(*) FROM ingest.match_candidate m
                               JOIN ingest.source_record sr USING (data_source, source_key)
                              WHERE m.status = 'open' AND sr.attributes->>'name' LIKE %s""", (like,)).fetchone()[0]
    out = {"ci_count": cis, "expected": servers + network, "duplicate_names": dups, "open_queue": queued,
           "ok": cis == servers + network and dups == 0}
    if dependents:
        dep_cis, per_parent = conn.execute(
            """SELECT count(DISTINCT k.ci_sys_id), count(DISTINCT (k.parent_ci_sys_id, k.family, k.value))
                 FROM ingest.dependent_key k JOIN cmdb.cmdb_ci p ON p.sys_id = k.parent_ci_sys_id
                WHERE p.name LIKE %s""", (f"{MARK}-srv-%",)).fetchone()
        waiting = conn.execute("""SELECT count(*) FROM ingest.source_record sr
                                   WHERE sr.data_source = 'BMC' AND sr.parent IS NOT NULL AND sr.source_key LIKE 'bmc-%%'
                                     AND NOT EXISTS (SELECT 1 FROM ingest.identity_link l WHERE l.active
                                                        AND l.data_source = sr.data_source
                                                        AND l.source_key = sr.source_key)""").fetchone()[0]
        out.update(dependent_cis=dep_cis, dependent_expected=servers * dependents, dependent_waiting=waiting,
                   ok=out["ok"] and dep_cis == per_parent == servers * dependents and waiting == 0)
    return out


def phase_api(md: Any, reps: int, progress: Callable[[str], None]) -> dict[str, Any]:
    from fastapi.testclient import TestClient

    from evren_api import create_app
    from evren_api.config import Settings

    st = Settings.from_env({"EVREN_AUTH_MODE": "dev", "EVREN_DEV_USER": "yuk.testi", "EVREN_DEV_NAME": "Yük testi",
                            "EVREN_DEV_ROLES": "evren_reader,evren_config_manager,evren_data_steward",
                            "EVREN_DB_POOL_SIZE": "2"})
    out: dict[str, Any] = {}
    with TestClient(create_app(st)) as c, psycopg.connect(database_url(), autocommit=True) as conn:
        server = conn.execute(f"SELECT sys_id FROM cmdb.cmdb_ci WHERE name = '{MARK}-srv-00042' LIMIT 1").fetchone()  # noqa: S608 - sabit
        switch = conn.execute(f"SELECT sys_id FROM cmdb.cmdb_ci WHERE name = '{MARK}-net-000042' LIMIT 1").fetchone()  # noqa: S608 - sabit
        sid = server[0] if server else None
        checks: list[tuple[str, str]] = [
            ("ci_list", "/api/v1/ci?limit=50"),
            ("ci_list_class", "/api/v1/ci?class=cmdb_ci_linux_server&limit=50"),
            ("ci_list_name", f"/api/v1/ci?q={MARK}-srv-0123&limit=50"),
            ("ci_list_source", "/api/v1/ci?source=Defender&limit=50"),
            ("findings", "/api/v1/quality/findings?limit=100"),
            ("rules_impact", "/api/v1/rules/impact"),
        ]
        if sid:
            checks += [("ci_detail", f"/api/v1/ci/{sid}"), ("ci_coverage", f"/api/v1/ci/{sid}/coverage"),
                       ("ci_impact", f"/api/v1/ci/{sid}/impact?direction=up&depth=4")]
        if switch:
            checks.append(("ci_detail_switch", f"/api/v1/ci/{switch[0]}"))
        for key, path in checks:
            first = c.get(path)
            if first.status_code != 200:
                out[key] = {"status": first.status_code}
                continue
            out[key] = {"path": path, **_latency(lambda p=path: c.get(p), reps)}
            progress(f"  API {key}: p50 {out[key]['p50_ms']} ms")
    return out


def phase_governance(md: Any, progress: Callable[[str], None]) -> dict[str, Any]:
    from evren_core.governance import ServiceNowTaskSimulator
    from evren_governance import GovernanceConfig, GovernanceWorker
    from evren_governance.quality import RuleEvaluator, snapshot_health

    with psycopg.connect(database_url(), autocommit=True) as conn:
        conn.execute("UPDATE insight.quality_rule SET state = 'paused' WHERE state = 'active'")
        rid = conn.execute(
            """INSERT INTO insight.quality_rule (name, check_kind, params, scope_class, scope_query, dimension, severity,
                                                 task_title, channel, state, next_run_at, max_findings, created_by)
               VALUES (%s, 'coverage_gap', %s, 'cmdb_ci_server', 'used_for=Production', 'coverage', 'high',
                       'Kapsamı tamamlayın', 'evren', 'active', now() - interval '1 minute', 50000, 'yuk.testi')
               RETURNING sys_id""",
            (f"Yük testi kapsamı {uuid.uuid4().hex[:6]}",
             Jsonb({"roles": ["Monitoring", "EndpointSecurity"], "observed_by": ["Discovery"],
                    "observed_within_hours": 48}))).fetchone()[0]
    cfg = GovernanceConfig(conninfo=database_url(), worker_id="yuk-testi", sync_minutes=1)
    worker = GovernanceWorker(cfg, transport=ServiceNowTaskSimulator(), connect=lambda: psycopg.connect(database_url()))
    totals: Counter[str] = Counter()
    with worker.open() as conn:
        t0 = time.perf_counter()
        RuleEvaluator(md, worker._event).cycle(conn, totals)
        rule_s = time.perf_counter() - t0
        run = conn.execute("SELECT status, in_scope, matched, opened, tasks_opened, note FROM insight.quality_rule_run "
                           "WHERE rule = %s ORDER BY id DESC LIMIT 1", (rid,)).fetchone()
        progress(f"  kural: {rule_s:.1f} sn, {run}")
        t1 = time.perf_counter()
        snapshot_health(conn, md, force=True)
        health_s = time.perf_counter() - t1
    with psycopg.connect(database_url(), autocommit=True) as conn:
        prio = dict(conn.execute("SELECT priority, count(*) FROM gov.task WHERE source = 'rule' AND source_ref IN "
                                 "(SELECT sys_id FROM insight.finding WHERE rule = %s) GROUP BY 1", (rid,)).fetchall())
    return {"coverage_rule": {"seconds": round(rule_s, 2), "status": run[0], "in_scope": run[1], "findings": run[2],
                              "opened": run[3], "tasks": run[4], "note": run[5],
                              "tasks_by_priority": {str(k): v for k, v in prio.items()}},
            "health_snapshot_s": round(health_s, 2)}


def seed_history(conn: psycopg.Connection[Any], servers: int, network: int) -> None:
    """Devre kesici taban çizgisi: kaynak başına altı sağlıklı geçmiş çalışma (beklenen kayıt sayısıyla). Yoksa ilk
    çalışmalar "uyarı" olur ve kapsam kuralı sonuç vermez (üretimde de ilk haftalar böyledir)."""
    expected = {"ServiceNow": servers * 9 // 10 + network * 3 // 5, "BMC": servers, "NNMi": network,
                "Zabbix": servers * 85 // 100 + (network + 1) // 2, "Defender": servers * 9 // 10}
    with conn.transaction():
        for ds, n in expected.items():
            for k in range(6, 0, -1):
                started = datetime.now(UTC) - timedelta(days=k)
                conn.execute("""INSERT INTO ingest.source_run (run_id, data_source, mode, started_at, finished_at,
                                       completed, record_count, changed_count, breaker_state, notes)
                                VALUES (%s, %s, 'snapshot', %s, %s, true, %s, 0, 'ok', 'yük testi geçmişi')""",
                             (uuid.uuid4(), ds, started, started + timedelta(minutes=9), n))


def environment(conn: psycopg.Connection[Any]) -> dict[str, Any]:
    settings = dict(conn.execute("""SELECT name, setting || coalesce(' ' || unit, '') FROM pg_settings
                                     WHERE name IN ('shared_buffers', 'work_mem', 'max_wal_size', 'synchronous_commit',
                                                    'effective_cache_size')""").fetchall())
    counts = dict(conn.execute("""SELECT 'ci', count(*) FROM cmdb.cmdb_ci UNION ALL
                                  SELECT 'source_record', count(*) FROM ingest.source_record UNION ALL
                                  SELECT 'identity_link', count(*) FROM ingest.identity_link UNION ALL
                                  SELECT 'match_candidate_open', count(*) FROM ingest.match_candidate WHERE status = 'open'
                                  UNION ALL SELECT 'ci_change', count(*) FROM audit.ci_change""").fetchall())
    size = conn.execute("SELECT pg_size_pretty(pg_database_size(current_database()))").fetchone()[0]
    return {"cpu": os.cpu_count(), "python": platform.python_version(), "machine": platform.machine(),
            "postgres": conn.execute("SHOW server_version").fetchone()[0], "pg_settings": settings,
            "counts": counts, "database_size": size}


def _ingest_main(conn: psycopg.Connection[Any], md: Any, args: argparse.Namespace, report: dict[str, Any],
                 progress: Callable[[str], None]) -> None:
    conn.execute("SET ROLE evren_app_reconciler")
    t0 = time.perf_counter()
    report["ingest"] = phase_ingest(conn, md, args.servers, args.network, progress, batch=args.batch,
                                    workers=args.workers, dependents=args.dependents)
    report["ingest_total_s"] = round(time.perf_counter() - t0, 1)
    conn.execute("RESET ROLE")
    conn.execute("ANALYZE")
    report["environment"] = environment(conn)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--servers", type=int, default=40000)
    ap.add_argument("--network", type=int, default=100000)
    ap.add_argument("--api-reps", type=int, default=20)
    ap.add_argument("--batch", type=int, default=20,
                    help="tek işlemde uygulanan kayıt sayısı (tüketicinin tx_batch'i; 1: kayıt başına işlem)")
    ap.add_argument("--workers", type=int, default=1, help="paralel alım çalışanı (bölüm başına bir tüketici gibi)")
    ap.add_argument("--dependents", type=int, default=0,
                    help="keşifin sunucu başına gönderdiği bağımlı kayıt (yazılım, dosya sistemi; F1-23)")
    ap.add_argument("--reuse", action="store_true",
                    help="alım yapılmaz: önceki yük testinin verisinde yalnız görev çalışanı ve API yeniden ölçülür "
                         "(ör. dizin değişikliğinden sonra)")
    ap.add_argument("--skip-api", action="store_true")
    ap.add_argument("--skip-governance", action="store_true")
    ap.add_argument("--report", help="JSON raporu yazılacak dosya")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    progress = (lambda _m: None) if args.quiet else (lambda m: print(m, flush=True))
    md = load_metadata(REPO_ROOT / "metadata")
    report: dict[str, Any] = {"started_at": datetime.now(UTC).isoformat(), "servers": args.servers,
                              "network": args.network, "batch": args.batch, "workers": args.workers,
                              "dependents": args.dependents}
    with psycopg.connect(database_url(), autocommit=True) as conn:
        existing = conn.execute(f"SELECT count(*) FROM cmdb.cmdb_ci WHERE name LIKE '{MARK}-%'").fetchone()[0]  # noqa: S608 - sabit
        if args.reuse:
            if not existing:
                print("--reuse: veritabanında yük testi verisi yok.", file=sys.stderr)
                return 2
            report["reuse"] = True
            conn.execute("ANALYZE")
            report["environment"] = environment(conn)
        elif existing:
            print("Veritabanında önceki yük testinin CI'ları var; boş bir veritabanı kullanın (veya --reuse).",
                  file=sys.stderr)
            return 2
    with psycopg.connect(database_url(), autocommit=True) as conn:
        if not args.reuse:
            seed_history(conn, args.servers, args.network)
            _ingest_main(conn, md, args, report, progress)
    if not args.skip_governance:
        report["governance"] = phase_governance(md, progress)
    if not args.skip_api:
        report["api"] = phase_api(md, args.api_reps, progress)
    report["finished_at"] = datetime.now(UTC).isoformat()
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
