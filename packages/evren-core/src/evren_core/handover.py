"""Devredilen modüllerin dondurulması (O1, ADR-0095, ADR-0096).

Evren yalnız CMDB'nin görevini üstlenir (kural 12). Başka uygulamanın işi olan modüller, alan uygulama canlıya geçene
kadar Evren'de **dondurulur**: menüden kalkar, API uçları 410 ``devredildi`` döner, görev çalışanı işlerini yapmaz, MCP
araçları ve kurum politikaları listelenmez. Kod, veri ve testler silinmez; alan uygulama canlıya geçince kaldırılır.

Tek kaynak bu katalogdur: API, görev çalışanı ve arayüz (``/api/v1/me`` içindeki ``frozen``) aynı listeyi kullanır.

``EVREN_ENABLE_HANDOVER`` modülleri geçici olarak açar (``all`` ya da virgüllü kimlikler). Yalnız testler ve geçiş
denemesi içindir; üretimde verilemez (ön denetim reddeder). Boşsa bütün modüller kapalıdır.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

ENV = "EVREN_ENABLE_HANDOVER"


@dataclass(frozen=True)
class Module:
    """Devredilen bir modül: ne olduğu, nereye gittiği ve Evren'de neyin kapandığı."""

    id: str
    label: str
    to: str
    reason: str
    routes: tuple[str, ...] = ()  # arayüz rotaları (sekme)
    policies: tuple[str, ...] = ()  # kurum politikaları (Politikalar ekranı, set_policy)
    schema_ops: tuple[str, ...] = ()  # şema değişiklik seti işlemleri
    mcp_tools: tuple[str, ...] = ()
    mcp_prompts: tuple[str, ...] = ()
    controls: tuple[str, ...] = ()  # CMDB tabanlı hazır kontroller (GRC'ye gönderilenler)

    def to_json(self) -> dict[str, object]:
        return {"id": self.id, "label": self.label, "to": self.to, "reason": self.reason, "routes": list(self.routes)}


MODULES: dict[str, Module] = {m.id: m for m in (
    Module("itsm", "Süreç kayıtları: olay, problem, değişiklik ve talep kayıtları, onaylar, iş süreleri ve süreç tanımı",
           "ITSM", "Süreç kayıtlarını ITSM uygulaması yönetir; Evren CI tanıma, etki ve 'ne değişti?' verir.",
           routes=("kayitlar", "onaylar", "surec-tanimi"), policies=("sla",), schema_ops=("set_process",)),
    Module("change", "Değişiklik yönetimi: risk düzeyi, onay kuralları, dondurma takvimi ve değişiklik planı taslağı",
           "ITSM", "Değişikliğin riskine ve onayına ITSM karar verir; Evren etkiyi, CI'da ne değiştiğini ve yetkisiz "
           "değişikliği verir.",
           routes=("degisiklikler", "degisiklik-plani"), policies=("change_risk",),
           mcp_tools=("change_risk", "draft_change_plan"), mcp_prompts=("degisiklik-plani",)),
    Module("exposure", "Zafiyet ve maruziyet önceliklendirmesi ve görevleri", "GRC",
           "Riske GRC karar verir; Evren CI, kritiklik, hizmet zinciri ve uç nokta kaydının CI eşlemesini verir.",
           routes=("maruziyet",), policies=("exposure",), controls=("CMDB-07",)),
    Module("cost", "Hizmete ve birime maliyet dağıtımı", "PPM ya da finans",
           "Maliyet dağıtımı CMDB'nin işi değil; maliyet alanları CI özniteliği olarak kalır.",
           routes=("maliyet",), policies=("cost",)),
)}


class HandoverError(ValueError):
    pass


def parse_enabled(value: str | None) -> frozenset[str]:
    """``EVREN_ENABLE_HANDOVER`` değeri → açık modüller. ``all`` hepsini açar; bilinmeyen kimlik hatadır."""
    raw = (value or "").strip()
    if not raw:
        return frozenset()
    if raw == "all":
        return frozenset(MODULES)
    ids = {p.strip() for p in raw.split(",") if p.strip()}
    unknown = sorted(ids - set(MODULES))
    if unknown:
        raise HandoverError(f"{ENV}: bilinmeyen modül {', '.join(unknown)} (geçerli: all, {', '.join(MODULES)})")
    return frozenset(ids)


@dataclass(frozen=True)
class Handover:
    """Hangi modüllerin açık olduğu. Öntanımlı: hepsi kapalı (donmuş)."""

    enabled: frozenset[str] = frozenset()

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Handover:
        return cls(parse_enabled(env.get(ENV)))

    @classmethod
    def everything(cls) -> Handover:
        return cls(frozenset(MODULES))

    def frozen(self, module_id: str) -> bool:
        if module_id not in MODULES:
            raise KeyError(module_id)
        return module_id not in self.enabled

    def frozen_modules(self) -> list[Module]:
        return [m for m in MODULES.values() if m.id not in self.enabled]

    def _frozen_values(self, attr: str) -> frozenset[str]:
        return frozenset(v for m in self.frozen_modules() for v in getattr(m, attr))

    def frozen_routes(self) -> frozenset[str]:
        return self._frozen_values("routes")

    def frozen_policies(self) -> frozenset[str]:
        return self._frozen_values("policies")

    def frozen_schema_ops(self) -> frozenset[str]:
        return self._frozen_values("schema_ops")

    def frozen_mcp_tools(self) -> frozenset[str]:
        return self._frozen_values("mcp_tools")

    def frozen_mcp_prompts(self) -> frozenset[str]:
        return self._frozen_values("mcp_prompts")

    def frozen_controls(self) -> frozenset[str]:
        return self._frozen_values("controls")

    def module_of_policy(self, policy: str) -> Module | None:
        return next((m for m in self.frozen_modules() if policy in m.policies), None)

    def module_of_op(self, op: str) -> Module | None:
        return next((m for m in self.frozen_modules() if op in m.schema_ops), None)


def message(module: Module) -> str:
    """Donmuş modüle gelen isteğin Türkçe yanıtı (410)."""
    return (f"{module.label} {module.to} uygulamasına devredildi; Evren'de kapalıdır (ADR-0095). "
            f"{module.reason}")


def check_catalog(names: Iterable[str], attr: str) -> list[str]:
    """Katalogdaki adların gerçekten var olduğunu denetler (test ve açılışta): ``attr`` alanındaki her ad
    ``names`` içinde olmalı."""
    known = set(names)
    return [f"{m.id}.{attr}: {v}" for m in MODULES.values() for v in getattr(m, attr) if v not in known]
