"""Entegrasyon kapıları ve adı konmuş tüketiciler (D1.3, ADR-0095 §6, ADR-0097).

Evren'e makine ve başka uygulamalar belirli kapılardan bağlanır. Kural: **bir kapı, ona adıyla bağlanmış bir tüketici
olmadan açılmaz.** Belirteçle (Entra erişim belirteci) girilen üç kapıda tüketici, belirtecin istemci uygulamasıdır
(``azp``); tüketici kaydı ``EVREN_INTEGRATION_CONSUMERS_FILE`` dosyasındadır. Kayıt yoksa bu üç kapı kapalıdır.

Öteki kapıların kendi adlı kimlikleri zaten vardır ve burada yönetilmez (``NAMED_ELSEWHERE``): alım geçidi ve IRE
uyumlu alım ucu bağlayıcı belirteciyle (adıyla verilir, iptal edilir), olay aboneliği adlı abonelikle, Kafka servis
kullanıcısı ve ACL'yle, metrikler belirteç dosyasıyla.

Dosya biçimi (sır değildir; satır başına bir tüketici, ``#`` açıklama)::

    # ad            istemci kimliği (Entra uygulaması)        kapılar
    grc-platformu   11111111-2222-4333-8444-555555555555      table_api,rest
    kurum-mcp       66666666-7777-4888-9999-000000000000      mcp
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

ENV = "EVREN_INTEGRATION_CONSUMERS_FILE"
GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
NAME = re.compile(r"^[a-z][a-z0-9-]{1,40}$")


@dataclass(frozen=True)
class Gate:
    id: str
    label: str
    path: str


#: Belirteçle girilen kapılar: tüketici kaydı burada denetlenir
GATES: dict[str, Gate] = {g.id: g for g in (
    Gate("rest", "REST okuma (belirteçle)", "/api/v1"),
    Gate("table_api", "ServiceNow uyumlu Table API", "/api/now/table"),
    Gate("mcp", "Evren MCP sunucusu", "/mcp"),
)}

#: Kendi adlı kimliğiyle açılan kapılar (belgelemek ve sistem durumunda göstermek için)
NAMED_ELSEWHERE: dict[str, str] = {
    "ingest": "Alım geçidi ve IRE uyumlu alım: bağlayıcı belirteci (adıyla verilir, iptal edilir; ADR-0017, ADR-0045)",
    "webhook": "Olay aboneliği: adlı abonelik, imzalı teslim, alıcı adresi denetimi (ADR-0059)",
    "kafka": "Olay omurgası: servis başına SCRAM kullanıcısı ve konu ACL'leri (docs/17)",
    "metrics": "Metrikler: belirteç dosyası verilmezse kapalı (ADR-0040)",
}


class ConsumerError(ValueError):
    pass


@dataclass(frozen=True)
class Consumer:
    name: str
    client_id: str
    gates: frozenset[str]

    def to_json(self) -> dict[str, object]:
        return {"name": self.name, "client_id": self.client_id, "gates": sorted(self.gates)}


def parse_consumers(text: str) -> dict[str, Consumer]:
    """Tüketici kaydı → istemci kimliği başına tüketici. Biçim hatası, bilinmeyen kapı, yinelenen ad ya da istemci
    kimliği hatadır (servis açılmaz): yanlış yazılmış bir satır sessizce kapıyı açmamalı ya da kapatmamalı."""
    by_client: dict[str, Consumer] = {}
    names: set[str] = set()
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 3:
            raise ConsumerError(f"{ENV} satır {n}: 'ad istemci-kimliği kapı[,kapı]' biçiminde üç alan olmalı")
        name, client, gates_raw = parts[0], parts[1].lower(), parts[2]
        if not NAME.match(name):
            raise ConsumerError(f"{ENV} satır {n}: ad küçük harf, rakam ve tire olmalı (2–41 karakter)")
        if not GUID.match(client):
            raise ConsumerError(f"{ENV} satır {n}: istemci kimliği GUID olmalı")
        gates = {g.strip() for g in gates_raw.split(",") if g.strip()}
        unknown = sorted(gates - set(GATES))
        if not gates or unknown:
            raise ConsumerError(f"{ENV} satır {n}: bilinmeyen kapı {', '.join(unknown) or '(boş)'} "
                                f"(geçerli: {', '.join(GATES)})")
        if name in names:
            raise ConsumerError(f"{ENV} satır {n}: '{name}' adı ikinci kez kullanılmış")
        if client in by_client:
            raise ConsumerError(f"{ENV} satır {n}: istemci kimliği ikinci kez kayıtlı ('{by_client[client].name}')")
        names.add(name)
        by_client[client] = Consumer(name, client, frozenset(gates))
    return by_client


@dataclass(frozen=True)
class Registry:
    """Tüketici kaydı. Kayıt verilmemişse (``configured=False``) belirteçli kapıların hepsi kapalıdır."""

    consumers: dict[str, Consumer] = field(default_factory=dict)
    configured: bool = False

    @classmethod
    def load(cls, path: str | None) -> Registry:
        if not path:
            return cls()
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError:
            raise ConsumerError(f"{ENV} okunamadı") from None
        return cls(parse_consumers(text), True)

    @classmethod
    def of(cls, consumers: Iterable[Consumer]) -> Registry:
        return cls({c.client_id: c for c in consumers}, True)

    def allowed(self, client_id: str | None, gate: str) -> Consumer | None:
        """Belirtecin istemci uygulaması bu kapıya bağlı bir tüketici mi? Değilse ``None`` (kapı kapalı)."""
        if gate not in GATES:
            raise KeyError(gate)
        consumer = self.consumers.get((client_id or "").lower())
        return consumer if consumer is not None and gate in consumer.gates else None

    def status(self) -> list[dict[str, object]]:
        """Kapı başına durum: açık (en az bir tüketici) ya da kapalı; tüketici adları. Sistem durumu ve belge için."""
        out: list[dict[str, object]] = []
        for g in GATES.values():
            names = sorted(c.name for c in self.consumers.values() if g.id in c.gates)
            out.append({"id": g.id, "label": g.label, "path": g.path, "open": bool(names), "consumers": names})
        return out
