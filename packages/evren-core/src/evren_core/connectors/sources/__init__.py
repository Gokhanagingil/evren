"""Kaynak istemcileri kaydı (U5, ADR-0020). Her kaynak: istemci, kimlik doğrulama türü, eşleme klasörü, simülatör.

Yeni kaynak eklemek: ``sources/<kaynak>.py`` içinde ``SourceClient`` (``data_source`` + ``fetch``) ve mümkünse bir
simülatör yazılır, burada ``SOURCES``'a eklenir; eşleme ``connectors/<klasör>/*mapping.yaml`` dosyalarındadır.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ...reference import CHANGE_TABLES
from ..http import HttpClient, Transport
from .automic import AutomicClient, AutomicSimulator
from .bmc_discovery import BMCDiscoveryClient, BMCDiscoverySimulator
from .defender import DEFAULT_SCOPE, DefenderClient, DefenderSimulator
from .entra import DEFAULT_SCOPE as GRAPH_SCOPE
from .entra import EntraClient, EntraSimulator
from .nnmi import NNMiClient, NNMiSimulator
from .self_service import SelfServiceClient, SelfServiceSimulator
from .servicenow import CHANGE_QUERIES, ServiceNowClient, ServiceNowSimulator
from .vcenter import VCenterClient, VCenterSimulator
from .zabbix import ZabbixClient, ZabbixSimulator

__all__ = ["SOURCES", "SourceSpec"]


@dataclass(frozen=True)
class SourceSpec:
    key: str
    data_source: str
    # login: kullanıcı + parola dosyası istemciye verilir (oturum açar); oauth: Entra istemci kimliği akışı
    auth: Literal["bearer", "basic", "login", "oauth"]
    mapping_dir: str
    build: Callable[[HttpClient, Mapping[str, Any]], Any]
    simulator: Callable[[Path], Transport] | None = None
    options: tuple[str, ...] = ()
    default_url: str | None = None  # bilinen API adresi (bulut hizmetleri); simülasyon ve kayıt bu adresle çalışır


SOURCES: dict[str, SourceSpec] = {
    "zabbix": SourceSpec(
        key="zabbix", data_source="Zabbix", auth="bearer", mapping_dir="zabbix",
        build=lambda http, opts: ZabbixClient(http, page_size=int(opts.get("page_size", 500))),
        simulator=ZabbixSimulator.from_dir, options=("page_size",)),
    "vcenter": SourceSpec(
        key="vcenter", data_source="vCenter", auth="login", mapping_dir="vcenter",
        build=lambda http, opts: VCenterClient(http, user=opts["credentials"][0], password=opts["credentials"][1],
                                               release=str(opts.get("release", "8.0.1.0")),
                                               page_size=int(opts.get("page_size", 500))),
        simulator=VCenterSimulator.from_dir, options=("page_size", "release")),
    "servicenow": SourceSpec(
        key="servicenow", data_source="ServiceNow", auth="basic", mapping_dir="servicenow_cmdb",
        build=lambda http, opts: ServiceNowClient(http, page_size=int(opts.get("page_size", 1000))),
        simulator=ServiceNowSimulator.from_dir, options=("page_size",)),
    # Değişiklik kayıtları (ADR-0025): aynı Table API, ayrı veri kaynağı ve rol (ChangeManagement), ayrı eşleme.
    "servicenow_change": SourceSpec(
        key="servicenow_change", data_source="ServiceNowChange", auth="basic", mapping_dir="servicenow_change",
        build=lambda http, opts: ServiceNowClient(
            http, tables=tuple(CHANGE_TABLES), queries=CHANGE_QUERIES, data_source="ServiceNowChange",
            lookback_days=int(opts.get("lookback_days", 30)), page_size=int(opts.get("page_size", 1000))),
        simulator=ServiceNowSimulator.from_dir, options=("page_size", "lookback_days")),
    "bmc_discovery": SourceSpec(
        key="bmc_discovery", data_source="BMC", auth="bearer", mapping_dir="bmc_discovery",
        build=lambda http, opts: BMCDiscoveryClient(http, release=str(opts.get("release", "1.12")),
                                                    page_size=int(opts.get("page_size", 500))),
        simulator=BMCDiscoverySimulator.from_dir, options=("page_size", "release")),
    "defender": SourceSpec(
        key="defender", data_source="Defender", auth="oauth", mapping_dir="defender",
        build=lambda http, opts: DefenderClient(
            http, opts["oauth"]["login"], tenant=opts["oauth"]["tenant"], client_id=opts["oauth"]["client_id"],
            client_secret=opts["oauth"]["client_secret"], scope=opts["oauth"].get("scope") or DEFAULT_SCOPE,
            page_size=int(opts.get("page_size", 1000))),
        simulator=DefenderSimulator.from_dir, options=("page_size",), default_url=DefenderSimulator.API),
    # Kurum dizini (M1.4, ADR-0101): kişi, güvenlik grubu ve üyelik; Graph istemci kimliği akışı (Defender ile aynı)
    "entra": SourceSpec(
        key="entra", data_source="EntraID", auth="oauth", mapping_dir="entra",
        build=lambda http, opts: EntraClient(
            http, opts["oauth"]["login"], tenant=opts["oauth"]["tenant"], client_id=opts["oauth"]["client_id"],
            client_secret=opts["oauth"]["client_secret"], scope=opts["oauth"].get("scope") or GRAPH_SCOPE,
            page_size=int(opts.get("page_size", 999))),
        simulator=EntraSimulator.from_dir, options=("page_size",), default_url="https://graph.microsoft.com"),
    "nnmi": SourceSpec(
        key="nnmi", data_source="NNMi", auth="basic", mapping_dir="nnmi",
        build=lambda http, opts: NNMiClient(http, page_size=int(opts.get("page_size", 500))),
        simulator=NNMiSimulator.from_dir, options=("page_size",)),
    # Hazırlama rolü: otomasyon işlerinin geçmişi, onaylı değişiklik kanıtı (F1-31, ADR-0053). Adres istemci
    # numarasını içerir: https://awi.kurum.local:8088/ae/api/v1/100
    "automic": SourceSpec(
        key="automic", data_source="Automic", auth="basic", mapping_dir="automic",
        build=lambda http, opts: AutomicClient(http, page_size=int(opts.get("page_size", 200)),
                                               lookback_days=int(opts.get("lookback_days", 30))),
        simulator=AutomicSimulator.from_dir, options=("page_size", "lookback_days")),
    # Hazırlama rolü (F1-31, ADR-0052): kurum içi self-service uygulamasının salt okunur talep listesi
    "self_service": SourceSpec(
        key="self_service", data_source="SelfService", auth="bearer", mapping_dir="self_service",
        build=lambda http, opts: SelfServiceClient(http, page_size=int(opts.get("page_size", 500))),
        simulator=SelfServiceSimulator.from_dir, options=("page_size",)),
}
