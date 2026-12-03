#!/usr/bin/env python3
"""Üretim ön denetimi (D1.1, ADR-0093): yapılandırma, sır dosyaları ve servis yükleyicileri — kurulumdan önce.

    evren preflight --service api                 # konteynerin içinde (docker compose run --rm --no-deps api preflight --service api)
    sh deploy/production/preflight.sh             # bütün servisler, her biri kendi konteyner ayarıyla
    python tools/preflight.py --env-file evren.env --no-files   # yalnız kurallar (dosyasız; şablon denetimi gibi)
    python tools/preflight.py --template          # yapılandırma şablonunu yaz (deploy/production/evren.env.example)
    python tools/preflight.py --compose-env       # compose değişkenleri şablonu (deploy/production/compose.env.example)
    python tools/preflight.py --check-template    # depodaki iki şablon katalogla aynı mı (CI)
    python tools/preflight.py --layout            # servis başına sır klasörüne konacak dosyalar

İki katman: (1) üretim kuralları (``evren_core.preflight``: simülatör, düz HTTP, geliştirme anahtarı, yer tutucu,
eksik ayar, dosya izinleri); (2) servisin kendi yapılandırma yükleyicisi (servis açılırken ne derse o). Çıktıda sır
değeri yoktur. Hata varsa çıkış kodu 1.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in ("packages/evren-core/src", "services/api", "services/reconciler", "services/ingest-gateway",
           "services/indexer", "services/connector-runner", "services/governance", "services/sn-sync"):
    if str(REPO_ROOT / _p) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / _p))

from evren_core import preflight as pf  # noqa: E402

TEMPLATE = REPO_ROOT / "deploy" / "production" / "evren.env.example"
COMPOSE_ENV = REPO_ROOT / "deploy" / "production" / "compose.env.example"


def _loader(service: str) -> Callable[[Mapping[str, str]], object]:
    """Servisin açılışta kullandığı yapılandırma yükleyicisi (aynı doğrulama, aynı ileti)."""
    if service == "api":
        from evren_api.config import Settings
        return Settings.from_env
    if service in ("worker", "ingest"):
        from evren_reconciler.worker import WorkerConfig
        return WorkerConfig.from_env
    if service == "gateway":
        from evren_gateway import GatewaySettings
        return GatewaySettings.from_env
    if service == "indexer":
        from evren_indexer import IndexerConfig
        return IndexerConfig.from_env
    if service == "governance":
        from evren_governance.config import GovernanceConfig
        return GovernanceConfig.from_env
    if service == "sn-sync":
        from evren_sn_sync.config import ReplicaConfig
        return ReplicaConfig.from_env
    from evren_connector_runner.config import RunnerConfig
    return RunnerConfig.from_env


def loader_findings(env: Mapping[str, str], service: str) -> list[pf.Finding]:
    """Yükleyicinin reddi bir hata bulgusudur. Yükleyici iletileri sır içermeyecek biçimde yazılmıştır; beklenmeyen
    bir istisnada yalnızca sınıf adı yazılır."""
    try:
        _loader(service)(env)
    except (ValueError, OSError) as exc:
        msg = str(exc) if isinstance(exc, ValueError) else f"dosya okunamadı ({type(exc).__name__})"
        return [pf.Finding("hata", "yukleyici", service, None, f"Servis yapılandırması reddedildi: {msg[:300]}")]
    except Exception as exc:
        return [pf.Finding("hata", "yukleyici", service, None,
                           f"Servis yapılandırması yüklenemedi ({type(exc).__name__})")]
    return []


def run(env: Mapping[str, str], services: list[str], *, files: bool = True, loaders: bool = True) -> list[pf.Finding]:
    """Her servis kendi ortamıyla (ortak + servis başına) denetlenir; aynı bulgu bir kez yazılır."""
    out: list[pf.Finding] = []
    seen: set[tuple[str, str | None, str | None]] = set()
    for service in services:
        senv = pf.service_env(env, service)
        found = pf.check(senv, [service], files=files)
        if loaders and not pf.errors(found):  # kural hatası varsa yükleyici aynı şeyi bir daha söyler
            found += loader_findings(senv, service)
        for f in found:
            key = (f.code, f.setting, f.message)
            if key in seen:
                continue
            seen.add(key)
            out.append(f)
    order = {lvl: i for i, lvl in enumerate(pf.LEVELS)}
    return sorted(out, key=lambda f: (order[f.level], f.service or "", f.setting or "", f.code))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--service", action="append", choices=pf.SERVICES,
                    help="denetlenecek servis (birden çok verilebilir; öntanımlı hepsi)")
    ap.add_argument("--env-file", type=Path, help="ortam dosyası (öntanımlı: süreç ortamı)")
    ap.add_argument("--no-files", action="store_true", help="dosya varlığı ve izinlerini denetleme")
    ap.add_argument("--no-loaders", action="store_true", help="servis yükleyicilerini çalıştırma")
    ap.add_argument("--json", action="store_true", help="bulguları JSON olarak yaz")
    ap.add_argument("--quiet", action="store_true", help="bilgi düzeyindeki bulguları yazma")
    ap.add_argument("--template", action="store_true", help="yapılandırma şablonunu yaz")
    ap.add_argument("--compose-env", action="store_true", help="compose değişkenleri şablonunu yaz (.env)")
    ap.add_argument("--check-template", action="store_true", help="depodaki şablonlar güncel mi")
    ap.add_argument("--layout", action="store_true", help="servis başına sır dosyaları")
    args = ap.parse_args(argv)

    if args.template:
        sys.stdout.write(pf.render_template())
        return 0
    if args.compose_env:
        sys.stdout.write(pf.render_compose_env())
        return 0
    if args.check_template:
        stale = [(path, flag) for path, flag, text in ((TEMPLATE, "--template", pf.render_template()),
                                                       (COMPOSE_ENV, "--compose-env", pf.render_compose_env()))
                 if (path.read_text(encoding="utf-8") if path.is_file() else "") != text]
        for path, flag in stale:
            rel = path.relative_to(REPO_ROOT)
            print(f"{rel} güncel değil: python tools/preflight.py {flag} > {rel}", file=sys.stderr)
        if stale:
            return 1
        print("Yapılandırma şablonları güncel.")
        return 0
    if args.layout:
        sys.stdout.write(pf.layout_text())
        return 0

    if args.env_file:
        env = pf.parse_env_file(args.env_file.read_text(encoding="utf-8"))
    else:
        env = dict(os.environ)
    services = args.service or list(pf.SERVICES)
    # Yükleyiciler sır dosyalarını okur: dosyasız denetimde (şablon, CI) çalıştırılmaz
    findings = run(env, services, files=not args.no_files, loaders=not (args.no_loaders or args.no_files))
    if args.json:
        print(json.dumps({"ok": not pf.errors(findings), "findings": pf.as_dict(findings)}, ensure_ascii=False,
                         indent=2))
    else:
        for f in findings:
            if args.quiet and f.level == "bilgi":
                continue
            print(f.line())
        print(pf.summary(findings) + f" ({', '.join(services)})")
    return 1 if pf.errors(findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
