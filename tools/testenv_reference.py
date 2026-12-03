#!/usr/bin/env python3
"""Test ortamı referans dosyası (F1-44, ADR-0095/0098 "test ortamında bildirilmiş dosya kaynağı").

ServiceNow ve kurum dizini bağlanmadan önce test sunucusunda destek grubu, şirket, departman, maliyet merkezi, kişi ve
grup üyeliği gerekir; kural 13 gereği bunlar Evren'de oluşturulmaz. Bu araç kurumun verdiği CSV listelerini ServiceNow
Table API biçimine çevirir; ServiceNow bağlayıcısı bu klasörü kaynak yerine okur (``--simulate``) ve veri her kaynak
gibi alım geçidinden ve uzlaştırıcıdan geçer. Dosya ServiceNow'un yerine durur: satırlar "ServiceNow" kaynaklıdır.

Yalnız test ortamı: üretimde ``connector_run.py --simulate`` reddedilir (``EVREN_ENV=production``) ve ön denetim
simülatörlü bağlayıcı örneğini reddeder. Gerçek ServiceNow bağlanınca bu satırlar aynı ad anahtarıyla "Olası
mükerrerler"de görünür ve kanonik kayda eşlenir (ADR-0099).

Girdi klasörü (UTF-8 CSV, ``;`` ya da ``,`` ayraçlı, ilk satır başlık; bulunmayan dosya atlanır):

* ``sys_user_group.csv``  name; email; manager (kullanıcı adı); active
* ``core_company.csv``    name; customer; manufacturer; vendor; parent (şirket adı)
* ``cmn_department.csv``  name; company (şirket adı)
* ``cmn_cost_center.csv`` name; account_number; manager (kullanıcı adı); parent (adı); active
* ``sys_user.csv``        user_name; name; email; department (adı); company (şirket adı); active
* ``sys_user_grmember.csv`` group (grup adı); user (kullanıcı adı)

Kullanım (bağlayıcı ve alım geçidi olan ortamda)::

    python tools/testenv_reference.py --in testveri/ --out build/test-reference
    python tools/connector_run.py --connector servicenow --simulate build/test-reference

Alım geçidi olmayan test sunucusunda (``lite`` profili) ``--apply`` aynı kayıtları doğrudan uzlaştırıcı rolüyle
işler (``EVREN_DATABASE_URL_FILE``; demo yükleyicisi gibi). Çalışma ``delta`` kipindedir: dosyada olmayan satır
pasifleşmez, CI'lara dokunulmaz; bir satırı kapatmak için ``active`` sütununa ``false`` yazın.

sys_id verilmezse tablo + ad anahtarından kararlı üretilir (aynı dosya her yüklemede aynı satır).
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

from _bootstrap import REPO_ROOT as REPO
from _bootstrap import database_url
from evren_core.master_key import name_key
from evren_core.reference import REFERENCE_TABLES

#: Dosyası olan tablolar (konum Evren'de girilir: yetkili kaynağı Evren'dir, ADR-0098)
TABLES = ("sys_user_group", "core_company", "cmn_department", "cmn_cost_center", "sys_user", "sys_user_grmember")
#: ServiceNow bağlayıcısının sorguladığı öteki tablolar (boş gelir; CI dosyadan yüklenmez)
EMPTY_TABLES = ("cmdb_ci_server", "cmdb_ci_netgear", "cmn_location", "cmdb_model", "cmdb_rel_type",
                "cmdb_ci_business_app", "cmdb_ci_service", "cmdb_rel_ci")
#: Adla verilen başvurular: (tablo, sütun) → hedef tablo; kişi kullanıcı adıyla
REFS = {("sys_user_group", "manager"): "sys_user", ("core_company", "parent"): "core_company",
        ("cmn_department", "company"): "core_company", ("cmn_cost_center", "manager"): "sys_user",
        ("cmn_cost_center", "parent"): "cmn_cost_center", ("sys_user", "department"): "cmn_department",
        ("sys_user", "company"): "core_company", ("sys_user_grmember", "group"): "sys_user_group",
        ("sys_user_grmember", "user"): "sys_user"}
MAX_ROWS = 50_000


class FileError(ValueError):
    """Girdi dosyası kurala uymuyor (ileti satır ve sütunu söyler, değer içermez)."""


def sys_id_for(table: str, key: str) -> str:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"evren:test-file:{table}:{key}").hex


def _key(table: str, row: dict[str, str]) -> str:
    if table == "sys_user":
        return row.get("user_name", "").strip().lower()
    if table == "sys_user_grmember":
        return f"{name_key(row.get('group', ''))}:{row.get('user', '').strip().lower()}"
    return name_key(row.get("name", ""), company=table == "core_company")


def _read(path: Path) -> list[dict[str, str]]:
    text = path.read_text(encoding="utf-8-sig")
    header = text.splitlines()[0] if text else ""
    rows = list(csv.DictReader(io.StringIO(text), delimiter=";" if ";" in header else ","))
    if len(rows) > MAX_ROWS:
        raise FileError(f"{path.name}: en çok {MAX_ROWS} satır")
    return [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in rows]


def build(src: Path) -> dict[str, Any]:
    """CSV klasörü → ServiceNow simülatörünün ``tables.json`` belgesi."""
    raw = {t: _read(src / f"{t}.csv") for t in TABLES if (src / f"{t}.csv").is_file()}
    if not raw:
        raise FileError("girdi klasöründe tanınan CSV dosyası yok (ör. sys_user_group.csv)")
    index: dict[str, dict[str, str]] = {t: {} for t in TABLES}
    for table, rows in raw.items():
        allowed = set(REFERENCE_TABLES[table].columns) | {"sys_id"}
        for n, row in enumerate(rows, start=2):
            unknown = set(row) - allowed
            if unknown:
                raise FileError(f"{table}.csv: tanınmayan sütunlar {', '.join(sorted(unknown))}")
            key = _key(table, row)
            if not key or key == ":":
                raise FileError(f"{table}.csv satır {n}: ad (kişide kullanıcı adı) boş")
            if key in index[table]:
                raise FileError(f"{table}.csv satır {n}: aynı kayıt ikinci kez (ad anahtarı aynı)")
            index[table][key] = row.get("sys_id") or sys_id_for(table, key)
    out: dict[str, list[dict[str, str]]] = {t: [] for t in (*TABLES, *EMPTY_TABLES)}
    for table, rows in raw.items():
        for n, row in enumerate(rows, start=2):
            rec = {"sys_id": index[table][_key(table, row)], "sys_updated_on": "2026-01-01 00:00:00"}
            for col, value in row.items():
                if col == "sys_id" or value == "":
                    continue
                target = REFS.get((table, col))
                if target:
                    ref = (value.lower() if target == "sys_user"
                           else name_key(value, company=target == "core_company"))
                    if ref not in index[target]:
                        raise FileError(f"{table}.csv satır {n}: {col} başvurusu {target}.csv içinde bulunamadı")
                    value = index[target][ref]
                rec[col] = value
            out[table].append(rec)
    return {"evren_test_file": True, "tables": out}


class StoreGateway:
    """Alım geçidinin yerine uzlaştırıcı deposu (yalnız ``--apply``): kayıtlar aynı ``apply`` yolundan geçer."""

    batch_size = 500

    def __init__(self, store: Any) -> None:
        self.store = store

    def open_run(self, summary: Any) -> dict[str, Any]:
        self.store.start_run(summary.run_id, summary.data_source, mode=summary.mode, started_at=summary.started_at)
        return {}

    def send(self, run_id: Any, records: Any) -> int:
        for rec in records:
            self.store.apply(rec)
        return len(records)

    def complete(self, summary: Any) -> dict[str, Any]:
        verdict = self.store.finish_run(summary.run_id, completed=summary.completed, error_count=summary.error_count,
                                        finished_at=summary.finished_at, note="test ortamı dosya kaynağı")
        return {"state": verdict.state.value}


def apply(doc: dict[str, Any], conn: Any, role: str | None = "evren_app_reconciler") -> Any:
    """Belgeyi ServiceNow bağlayıcısının eşlemesiyle uzlaştırıcıdan geçirir (delta: hiçbir şey pasifleşmez)."""
    sys.path.insert(0, str(REPO / "services" / "reconciler"))
    from evren_core.connectors.http import HttpClient
    from evren_core.connectors.runtime import ConnectorRunner, load_mappings
    from evren_core.connectors.sources.servicenow import ServiceNowClient, ServiceNowSimulator
    from evren_core.metadata import load_metadata
    from evren_reconciler import ReconcilerStore

    if role:
        from psycopg import sql

        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
    store = ReconcilerStore(conn, load_metadata(REPO / "metadata"))
    client = ServiceNowClient(HttpClient("https://test-dosyasi.yerel", transport=ServiceNowSimulator(doc["tables"]),
                                         auth_header=HttpClient.basic("dosya", "dosya"), retries=0))
    return ConnectorRunner(client, load_mappings(REPO / "connectors" / "servicenow_cmdb", "ServiceNow"),
                           StoreGateway(store)).run(mode="delta")


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    env = dict(os.environ if env is None else env)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--in", dest="src", required=True, type=Path, help="CSV klasörü")
    out_or_apply = ap.add_mutually_exclusive_group(required=True)
    out_or_apply.add_argument("--out", type=Path, help="tables.json yazılacak klasör")
    out_or_apply.add_argument("--apply", action="store_true", help="doğrudan uzlaştırıcıya işle (alım geçidi yok)")
    args = ap.parse_args(argv)
    if env.get("EVREN_ENV") == "production":
        print("Hata: test ortamı dosya kaynağı üretimde kullanılamaz (kural 13; ana veri yetkili kaynağından gelir)",
              file=sys.stderr)
        return 2
    try:
        doc = build(args.src)
    except (FileError, OSError, csv.Error) as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 2
    if args.apply:
        import psycopg

        with psycopg.connect(database_url(), autocommit=True) as conn:
            report = apply(doc, conn)
        print(f"İşlendi: {report.sent} kayıt ({dict(report.by_class)}); çalışma {report.run_id}, "
              f"{'tamamlandı' if report.completed else 'yarım kaldı'}")
        return 0 if report.completed else 1
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "tables.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    counts = ", ".join(f"{t}: {len(v)}" for t, v in doc["tables"].items() if v)
    print(f"Yazıldı: {args.out / 'tables.json'} ({counts}). Yükleme: python tools/connector_run.py --connector "
          f"servicenow --simulate {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
