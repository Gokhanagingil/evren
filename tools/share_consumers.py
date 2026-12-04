#!/usr/bin/env python3
"""Veri paylaşımı tüketicileri: istenen durum → veritabanı (P2, ADR-0108; docs/19).

Evren'in ``share_v1`` paylaşım şemasını postgres_fdw ile okuyan uygulamalar (ITSM, GRC…) bir YAML dosyasında tanımlanır.
Bu araç dosyayı doğrular, veritabanıyla farkını gösterir ve **sahip rolüyle** uygular: tüketici başına parolasız giriş
rolü (``evren_share_<ad>``; kurum sertifikasıyla bağlanır), okuyucu grubuna üyelik, ``meta.share_consumer`` kaydı.
Dosyadan çıkan tüketici kapatılır (giriş kapanır, gruptan çıkar, satırlar anında kesilir; kayıt ve denetim izi kalır).
Servislerin rol açma yetkisi yoktur; bu yüzden panelden değil bu araçla uygulanır, panel yalnız gösterir.

    python tools/share_consumers.py check --file deploy/production/share-consumers.yaml
    python tools/share_consumers.py plan  --file deploy/production/share-consumers.yaml
    python tools/share_consumers.py apply --file deploy/production/share-consumers.yaml --by <kişi>
    python tools/share_consumers.py list
    python tools/share_consumers.py refresh-support     # destek sonu değerlerini şimdi hesapla (görev çalışanı saatte bir)
    python tools/share_consumers.py hint --name itsm    # tüketici tarafı: pg_hba satırı ve postgres_fdw komutları

Bağlantı: ``EVREN_DATABASE_URL_FILE`` / ``EVREN_DATABASE_URL`` veya libpq ortam değişkenleri (sahip rolü).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from _bootstrap import REPO_ROOT, database_url
from evren_core.metadata import load_metadata
from evren_core.share import CONTRACT_VERSION, ROLE_PREFIX, SCHEMA, apply, consumers_view, load_consumers, plan, refresh_support


def _load(path: str) -> list:
    md = load_metadata(REPO_ROOT / "metadata")
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        sys.exit(f"Dosya okunamadı: {exc}")
    consumers, errs = load_consumers(doc, hierarchy=md.hierarchy)
    if errs:
        for e in errs:
            print(f"  ✗ {e}", file=sys.stderr)
        sys.exit(f"{len(errs)} hata; hiçbir şey uygulanmadı.")
    return consumers


def _connect():
    import psycopg

    return psycopg.connect(database_url())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "plan", "apply"):
        p = sub.add_parser(name)
        p.add_argument("--file", required=True, help="istenen durum dosyası (YAML)")
        if name == "apply":
            p.add_argument("--by", required=True, help="uygulayan kişi (denetim izine yazılır)")
    sub.add_parser("list")
    sub.add_parser("refresh-support")
    h = sub.add_parser("hint")
    h.add_argument("--name", required=True, help="tüketici adı (ör. itsm)")
    h.add_argument("--host", default="<evren-veritabanı-sunucusu>")
    h.add_argument("--dbname", default="evren")
    args = ap.parse_args(argv)

    if args.cmd == "check":
        consumers = _load(args.file)
        print(f"Dosya geçerli: {len(consumers)} tüketici.")
        return 0
    if args.cmd == "hint":
        role = ROLE_PREFIX + args.name
        print(f"# Evren tarafı (pg_hba.conf; tüketici sunucusunun ağı ve kurum sertifikası, CN = {role}):")
        print(f"hostssl {args.dbname} {role} <tüketici-sunucusu>/32 cert")
        print("\n# Tüketici tarafı (kendi veritabanında, bir kez):")
        print("CREATE EXTENSION IF NOT EXISTS postgres_fdw;")
        print(f"CREATE SERVER evren FOREIGN DATA WRAPPER postgres_fdw OPTIONS (host '{args.host}', dbname "
              f"'{args.dbname}', sslmode 'verify-full', fetch_size '1000', options '-c statement_timeout=15000');")
        print(f"CREATE USER MAPPING FOR <uygulama_rolü> SERVER evren OPTIONS (user '{role}', "
              "sslcert '/yol/istemci.crt', sslkey '/yol/istemci.key');")
        print("CREATE SCHEMA IF NOT EXISTS evren;")
        print(f"IMPORT FOREIGN SCHEMA {SCHEMA} FROM SERVER evren INTO evren;")
        print(f"-- Sözleşme {CONTRACT_VERSION}: SELECT * FROM evren.contract; kapsamınız: "  # noqa: S608  # nosec B608 - yalnız ekrana yazılan örnek
              "SELECT * FROM evren.consumer;")
        return 0
    with _connect() as conn:
        if args.cmd == "list":
            rows = consumers_view(conn)
            if not rows:
                print("Kayıtlı tüketici yok.")
            for r in rows:
                state = "açık" if r["enabled"] else "kapalı"
                print(f"- {r['name']} ({r['role']}, {state}, en çok {r['connection_limit']} bağlantı): {r['description']}")
                print(f"    {r['scope']} Son değişiklik: {r['updated_at']} · {r['updated_by']}")
            return 0
        if args.cmd == "refresh-support":
            md = load_metadata(REPO_ROOT / "metadata")
            n = refresh_support(conn, md)
            conn.commit()
            print(f"Destek sonu değerleri yazıldı: {n} CI (yürürlükteki politika için görev çalışanını bekleyin; bu "
                  "komut dağıtılmış metadata'yı kullanır).")
            return 0
        consumers = _load(args.file)
        if args.cmd == "plan":
            steps, errs, _ = plan(conn, consumers)
            conn.rollback()
            for s in steps:
                print(f"- [{s.kind}] {s.text}")
            for e in errs:
                print(f"  ✗ {e}", file=sys.stderr)
            return 1 if errs else 0
        try:
            steps = apply(conn, consumers, args.by)
        except ValueError as exc:
            sys.exit(f"Uygulanmadı: {exc}")
        conn.commit()
        for s in steps:
            print(f"- [{s.kind}] {s.text}")
        print("Uygulandı. Yeni tüketici için pg_hba satırı ve tüketici tarafı komutları: "
              "python tools/share_consumers.py hint --name <ad>")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
