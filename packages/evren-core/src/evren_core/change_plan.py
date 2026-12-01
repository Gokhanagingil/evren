"""Değişiklik planı taslağı (Z1.10, F3-09, ADR-0075): kurallı, modelsiz.

Henüz açılmamış bir değişiklik için (CI'lar, pencere, tür) Evren'in bildiklerinden bir plan taslağı kurar:

* **Etki** — değişiklik sırasında CI'lar erişilemez olursa kesilen ve kapasite kaybıyla çalışan hizmetler ("ya şöyle
  olursa?" senaryosuyla, yedekli gruplar dahil);
* **Risk ve onay** — değişiklik zekâsının gerekçeli düzeyi ve risk düzeyine göre onay kuralı;
* **Zamanlama** — dondurma dönemi, çakışan değişiklikler ve en yakın uygun pencere önerisi;
* **Uygulama sırası** — yedekli grupta aynı anda en çok kaç üyenin bakımda olabileceği;
* **Ön kontroller, bildirim, doğrulama** — bayat veri, yakın geçmişteki yetkisiz değişiklik, açık anomali, hizmet bağı
  olmayan CI; uygulayan, etkilenen ve onaylayan gruplar; değişiklikten sonra neyin doğrulanacağı;
* **Evren'in bilmedikleri** — geri dönüş adımları, görülemeyen kayıtlar, eksik kritiklik ve bağlar.

Taslak hiçbir şeyi değiştirmez ve ServiceNow'a yazmaz (kural 11). ServiceNow değişiklik formunun planlama alanlarına
(``justification``, ``implementation_plan``, ``risk_impact_analysis``, ``backout_plan``, ``test_plan``) kopyalanacak düz
metin de üretilir; kişi kopyalar. Uygulama adımlarını ve geri dönüşü değişikliği yapan ekip yazar: Evren bilmediği adımı
uydurmaz. Yapay zekâ plan metni yazmaz; kurum asistanı bu taslağı MCP aracıyla alır (ADR-0075).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .change_control import fmt_local

__all__ = ["SN_FIELDS", "Group", "PlanInput", "Service", "Target", "draft", "next_free"]

TYPE_TR = {"standard": "Standart", "normal": "Normal", "emergency": "Acil"}
#: ServiceNow değişiklik formunun planlama alanları (change_request; herkese açık şema belgelerinden doğrulandı)
SN_FIELDS = {"justification": "Gerekçe", "implementation_plan": "Uygulama planı",
             "risk_impact_analysis": "Risk ve etki analizi", "backout_plan": "Geri dönüş planı", "test_plan": "Test planı"}
MAX_LISTED = 8
HORIZON = timedelta(days=60)


@dataclass(frozen=True)
class Target:
    """Değişikliğin CI'ı (okunabilen)."""
    sys_id: str
    name: str
    class_label: str
    support_group: str | None = None
    owner: str | None = None
    stale: bool = False
    unauthorized_recent: int = 0
    open_anomalies: int = 0
    sources: tuple[str, ...] = ()
    services: int = 0               # CI'ın etki zinciriyle ulaştığı hizmet sayısı
    is_service: bool = False        # CI'ın kendisi hizmet ya da uygulama


@dataclass(frozen=True)
class Service:
    """Değişiklik sırasında etkilenen hizmet (okunabilen)."""
    sys_id: str
    name: str
    state: str                      # "down" | "degraded"
    criticality: str | None = None
    production: bool = False
    owner: str | None = None
    support_group: str | None = None
    avoidable: bool = False         # yedekli grubun üyeleri sırayla alınırsa kesilmez (kapasite kaybıyla çalışır)


@dataclass(frozen=True)
class Group:
    """Değişikliğin üyelerine dokunduğu yedekli grup (küme)."""
    sys_id: str
    name: str
    members_total: int
    members_in_change: int
    min_up: int


@dataclass(frozen=True)
class PlanInput:
    change_type: str
    window: tuple[datetime, datetime] | None
    targets: Sequence[Target]
    risk_level: str
    risk_level_tr: str
    risk_factors: Sequence[tuple[str, str]]                # (anahtar, metin)
    approval_required: bool
    approval_groups: Sequence[str]
    approval_text: str
    title: str | None = None
    targets_hidden: int = 0
    services: Sequence[Service] = ()
    services_hidden: int = 0
    services_no_criticality: int = 0
    groups: Sequence[Group] = ()
    unlinked: Sequence[str] = ()                             # hiçbir hizmete ulaşmayan CI adları
    collisions: Sequence[tuple[str, str, tuple[datetime, datetime] | None]] = ()   # (numara, neden, pencere)
    freeze: Sequence[tuple[str, datetime, datetime]] = ()   # politikanın bütün dondurma dönemleri
    stale_days: int = 30
    history_days: int = 30
    confidence_text: str | None = None
    truncated: bool = False


@dataclass(frozen=True)
class Item:
    text: str
    tone: str = "neutral"           # "bad" | "warn" | "good" | "info" | "neutral"
    check: bool = False             # yapılacak iş (kontrol listesi maddesi)

    def to_json(self) -> dict[str, Any]:
        return {"text": self.text, "tone": self.tone, "check": self.check}


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    items: tuple[Item, ...]

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "items": [i.to_json() for i in self.items]}


@dataclass(frozen=True)
class ChangePlan:
    title: str
    summary: str
    sections: tuple[Section, ...]
    notify: tuple[dict[str, str], ...]
    suggested_window: tuple[datetime, datetime] | None
    servicenow: dict[str, str] = field(default_factory=dict)

    @property
    def text(self) -> str:
        """Bütün taslak düz metin (kopyalanır; HTML yok)."""
        lines = [self.title, "", self.summary]
        for s in self.sections:
            lines += ["", _upper(s.title)]
            lines += [f"{'[ ] ' if i.check else '- '}{i.text}" for i in s.items]
        lines += ["", "Bu taslağı Evren kurallı olarak üretti (CMDB, değişiklik politikası ve ilişki grafı). Uygulama "
                      "adımlarını ve geri dönüşü değişikliği yapan ekip tamamlar."]
        return "\n".join(lines)

    def to_json(self) -> dict[str, Any]:
        return {"title": self.title, "summary": self.summary, "sections": [s.to_json() for s in self.sections],
                "notify": list(self.notify), "text": self.text, "servicenow": self.servicenow,
                "suggested_window": None if self.suggested_window is None else {
                    "start": self.suggested_window[0].isoformat(), "end": self.suggested_window[1].isoformat(),
                    "text": f"{fmt_local(self.suggested_window[0])} – {fmt_local(self.suggested_window[1])}"}}


# ---------------------------------------------------------------------------------------------------- yardımcılar
def _names(items: Sequence[str], limit: int = MAX_LISTED) -> str:
    shown = ", ".join(items[:limit])
    return shown + (f" ve {len(items) - limit} tane daha" if len(items) > limit else "")


def next_free(window: tuple[datetime, datetime], busy: Sequence[tuple[datetime, datetime]],
              horizon: timedelta = HORIZON) -> tuple[datetime, datetime] | None:
    """Aynı süreli, ``busy`` aralıklarının hiçbiriyle örtüşmeyen en yakın pencere (başlangıçtan ileri doğru). Ufuk içinde
    yoksa None. Yalnız ileri kaydırır: önerilen pencere istenen başlangıçtan önce olmaz."""
    start, end = window
    length = end - start
    limit = start + horizon
    spans = sorted((s, e) for s, e in busy if e > s)
    moved = True
    while moved:
        moved = False
        for s, e in spans:
            if start < e and start + length > s:
                start = e
                moved = True
        if start > limit:
            return None
    return start, start + length


def _upper(text: str) -> str:
    """Türkçe büyük harf (i → İ, ı → I)."""
    return text.replace("i", "İ").replace("ı", "I").upper()


def _crit(s: Service) -> str:
    return f"iş kritikliği {s.criticality}" if s.criticality else "iş kritikliği girilmemiş"


# ---------------------------------------------------------------------------------------------------- taslak
def draft(inp: PlanInput) -> ChangePlan:
    targets = list(inp.targets)
    direct = [t for t in targets if t.is_service]
    down = [s for s in inp.services if s.state == "down"]
    degraded = [s for s in inp.services if s.state == "degraded"]
    kind = TYPE_TR.get(inp.change_type, inp.change_type)
    title = f"{inp.title.strip()} — değişiklik planı taslağı" if inp.title and inp.title.strip() else \
        f"{kind} değişiklik planı taslağı: {_names([t.name for t in targets], 3)}"

    # ---- özet
    n_ci = len(targets) + inp.targets_hidden
    if direct or down or degraded or inp.services_hidden:
        eff = []
        if direct:
            eff.append(f"değişiklik {len(direct)} hizmetin kendisine dokunur")
        if down:
            avoid = sum(1 for x in down if x.avoidable)
            eff.append(f"{len(down)} hizmet kesilir" + (
                "" if not avoid else " (uygulama sırasına uyulursa kesilmez)" if avoid == len(down) else
                f" ({avoid} tanesi uygulama sırasına uyulursa kesilmez)"))
        if degraded:
            eff.append(f"{len(degraded)} hizmet kapasite kaybıyla çalışır")
        if inp.services_hidden:
            eff.append(f"{inp.services_hidden} hizmet daha etkilenir (görme yetkiniz dışında)")
        effect = ", ".join(eff)
    elif inp.unlinked and len(inp.unlinked) >= len(targets):
        effect = "etki bilinmiyor, çünkü CI'lar hiçbir hizmete bağlı değil"
    else:
        effect = "kayıtlı bağlara göre hiçbir hizmet etkilenmez"
    approval = ("onay gerekir" + (f" ({_names(list(inp.approval_groups), 3)})" if inp.approval_groups else "")
                if inp.approval_required else "ayrıca onay gerekmez")
    summary = f"{n_ci} CI; değişiklik sırasında CI'lar erişilemez olursa {effect}. Risk {inp.risk_level_tr.lower()}; " \
              f"{approval}."

    sections: list[Section] = []

    # ---- kapsam
    scope = [Item(f"{t.name} ({t.class_label})" + (f" — uygulayan: {t.support_group}" if t.support_group else
                                                    " — destek grubu girilmemiş")
                  + (f"; sahibi: {t.owner}" if t.owner else ""), "warn" if not t.support_group else "neutral")
             for t in targets]
    if inp.targets_hidden:
        scope.append(Item(f"{inp.targets_hidden} CI görme yetkiniz dışında; plana adıyla girmedi.", "warn"))
    sections.append(Section("kapsam", "Kapsam", tuple(scope)))

    # ---- etki
    impact: list[Item] = [Item(f"Doğrudan: {t.name} ({t.class_label}) değişikliğin kendisinde; erişilemez olursa "
                               "kesilir.", "bad") for t in direct]
    for s in down[:MAX_LISTED]:
        if s.avoidable:
            impact.append(Item(f"Yedekli grubun üyeleri aynı anda alınırsa kesilir: {s.name} ({_crit(s)}"
                               f"{', üretim' if s.production else ''}). Uygulama sırasına uyulursa kesilmez, kapasite "
                               "kaybıyla çalışır.", "warn"))
        else:
            impact.append(Item(f"Kesilir: {s.name} ({_crit(s)}{', üretim' if s.production else ''}).", "bad"))
    for s in degraded[:MAX_LISTED]:
        impact.append(Item(f"Kapasite kaybıyla çalışır: {s.name} ({_crit(s)}).", "warn"))
    rest = max(0, len(down) - MAX_LISTED) + max(0, len(degraded) - MAX_LISTED)
    if rest:
        impact.append(Item(f"{rest} hizmet daha etkilenir (tam liste senaryo ekranında).", "warn"))
    if inp.services_hidden:
        impact.append(Item(f"{inp.services_hidden} etkilenen hizmet görme yetkiniz dışında; risk onları da hesaba katar.",
                           "warn"))
    if not impact and inp.unlinked and len(inp.unlinked) >= len(targets):
        impact.append(Item("Etki bilinmiyor: CI'lar hiçbir hizmete bağlı değil. Hizmet bağı kurulmadan etki "
                           "hesaplanamaz.", "warn"))
    elif not impact:
        impact.append(Item("Kayıtlı bağlara göre değişiklik sırasında hiçbir hizmet kesilmez.", "good"))
    elif inp.unlinked:
        impact.append(Item(f"{len(inp.unlinked)} CI hiçbir hizmete bağlı değil; etkisi hesaba katılamadı.", "warn"))
    impact.append(Item("Varsayım: değişiklik süresince CI'lar erişilemez. Kesinti gerektirmeyen bir değişiklikte etki "
                       "daha düşük olur.", "info"))
    sections.append(Section("etki", "Etki", tuple(impact)))

    # ---- risk ve onay
    risk_items = [Item(text, "bad" if inp.risk_level == "high" and i == 0 else "neutral")
                  for i, (_key, text) in enumerate(inp.risk_factors)]
    sections.append(Section("risk", f"Risk: {inp.risk_level_tr}", tuple(risk_items)))
    sections.append(Section("onay", "Onay", (Item(inp.approval_text, "warn" if inp.approval_required else "good"),)))

    # ---- zamanlama
    timing: list[Item] = []
    suggested: tuple[datetime, datetime] | None = None
    if inp.window is None:
        timing.append(Item("Planlı pencere seçilmedi: dondurma dönemi ve çakışan değişiklikler denetlenemedi. Pencere "
                           "seçin.", "warn", True))
    else:
        s0, e0 = inp.window
        timing.append(Item(f"Pencere: {fmt_local(s0)} – {fmt_local(e0)}.", "neutral"))
        hit = [(n, a, b) for n, a, b in inp.freeze if s0 < b and e0 > a]
        for n, a, b in hit:
            timing.append(Item(f"Dondurma dönemiyle örtüşüyor: {n} ({fmt_local(a)} – {fmt_local(b)}).", "bad"))
        for num, reason, w in inp.collisions[:MAX_LISTED]:
            when = f" ({fmt_local(w[0])} – {fmt_local(w[1])})" if w else ""
            timing.append(Item(f"Çakışan değişiklik: {num}, {reason}{when}. Sırayı ve sorumluyu birlikte belirleyin.",
                               "warn", True))
        if hit or inp.collisions:
            busy = [(a, b) for _n, a, b in inp.freeze] + [w for _n, _r, w in inp.collisions if w]
            suggested = next_free(inp.window, busy)
            if suggested is not None and suggested != inp.window:
                timing.append(Item(f"Dondurma dönemi ve çakışan değişikliklerle örtüşmeyen en yakın aynı süreli pencere: "
                                   f"{fmt_local(suggested[0])} – {fmt_local(suggested[1])}.", "info"))
            elif suggested is None:
                timing.append(Item(f"Önümüzdeki {HORIZON.days} günde örtüşmeyen aynı süreli pencere bulunamadı.", "warn"))
        else:
            timing.append(Item("Dondurma dönemiyle ve başka değişiklikle örtüşmüyor.", "good"))
    sections.append(Section("zamanlama", "Zamanlama", tuple(timing)))

    # ---- uygulama sırası (yedekli grup)
    order: list[Item] = []
    for g in inp.groups:
        spare = g.members_total - g.min_up
        if spare <= 0:
            order.append(Item(f"{g.name}: {g.members_total} üyenin hepsi çalışmalı (en az {g.min_up}); herhangi bir üyenin "
                              "bakımı grubu düşürür. Hizmet kesintisi planlayın.", "bad", True))
        elif g.members_in_change > spare:
            order.append(Item(f"{g.name}: değişiklikte {g.members_in_change} üye var, aynı anda en çok {spare} üye "
                              f"bakımda olabilir (toplam {g.members_total}, en az {g.min_up} çalışmalı). Üyeleri her "
                              f"seferde en çok {spare} üye olacak biçimde sırayla alın; alınanlar dönmeden sonrakilere "
                              "geçmeyin.", "warn", True))
        else:
            which = ("değişiklikteki üye alınabilir" if g.members_in_change == 1 else
                     f"değişiklikteki {g.members_in_change} üye birlikte alınabilir")
            order.append(Item(f"{g.name}: {which} (toplam {g.members_total}, en az {g.min_up} çalışmalı). Başlamadan "
                              "önce öteki üyelerin çalıştığını doğrulayın.", "info", True))
    if order:
        sections.append(Section("sira", "Uygulama sırası", tuple(order)))

    # ---- ön kontroller
    pre: list[Item] = []
    stale = [t.name for t in targets if t.stale]
    if stale:
        pre.append(Item(f"Kayıt güncel olmayabilir ({inp.stale_days} günden uzun süredir hiçbir kaynakta görülmüyor): "
                        f"{_names(stale)}. CI'ın yerinde ve kayıttaki gibi olduğunu doğrulayın.", "warn", True))
    unauth = [f"{t.name} ({t.unauthorized_recent})" for t in targets if t.unauthorized_recent]
    if unauth:
        pre.append(Item(f"Son {inp.history_days} günde yetkisiz değişiklik görülen CI'lar: {_names(unauth)}. Başlamadan "
                        "önce bugünkü yapılandırmayı kaydedin.", "warn", True))
    anom = [f"{t.name} ({t.open_anomalies})" for t in targets if t.open_anomalies]
    if anom:
        pre.append(Item(f"Açık anomalisi olan CI'lar: {_names(anom)}. Önce Anomaliler ekranında inceleyin.", "warn", True))
    if inp.unlinked:
        pre.append(Item(f"Hiçbir hizmete bağlı olmayan CI'lar: {_names(list(inp.unlinked))}. Etki eksik olabilir; "
                        "uygulama sahibine hangi hizmeti taşıdığını sorun.", "warn", True))
    hard = [x for x in down if not x.avoidable]
    if hard or direct:
        pre.append(Item(f"Kesilecek {len(hard) + len(direct)} hizmetin sahiplerine ve kullanıcılarına bakım duyurusu "
                        "yapın.", "neutral", True))
    if any(x.avoidable for x in down) or degraded:
        pre.append(Item("Kapasite kaybıyla çalışacak hizmetler için değişikliği yoğun saat dışına planlayın.", "neutral",
                        True))
    no_group = [t.name for t in targets if not t.support_group]
    if no_group:
        pre.append(Item(f"Destek grubu girilmemiş CI'lar: {_names(no_group)}. Uygulayacak ekibi belirleyin.", "warn", True))
    if not pre:
        pre.append(Item("Evren'in bildiği bir engel yok: veri güncel, yakın geçmişte yetkisiz değişiklik ve açık anomali "
                        "yok.", "good"))
    sections.append(Section("on-kontrol", "Ön kontroller", tuple(pre)))

    # ---- bildirim
    notify: dict[tuple[str, str], dict[str, str]] = {}

    def add(name: str | None, role: str, why: str) -> None:
        if name and (name, role) not in notify:
            notify[(name, role)] = {"name": name, "role": role, "why": why}

    for t in targets:
        add(t.support_group, "Uygulayan", f"{t.name} destek grubu")
    for t in direct:
        add(t.owner, "Etkilenen", f"{t.name} sahibi")
    for s in [*down, *degraded]:
        add(s.support_group, "Etkilenen", f"{s.name} destek grubu")
        add(s.owner, "Etkilenen", f"{s.name} sahibi")
    for g in inp.approval_groups if inp.approval_required else ():
        add(g, "Onaylayan", f"{inp.risk_level_tr} risk onay kuralı")
    notes = tuple(notify.values())
    if notes:
        by_role: dict[str, list[str]] = {}
        for n in notes:
            by_role.setdefault(n["role"], []).append(n["name"])
        sections.append(Section("bildirim", "Bildirim", tuple(Item(f"{role}: {_names(names)}.", "neutral")
                                                              for role, names in by_role.items())))

    # ---- doğrulama
    post: list[Item] = []
    if down or degraded:
        post.append(Item(f"Etkilenen hizmetlerin yeniden çalıştığını doğrulayın: {_names([s.name for s in [*down, *degraded]])}.",
                         "neutral", True))
    srcs = sorted({s for t in targets for s in t.sources})
    if srcs:
        post.append(Item(f"Değişiklik kapandıktan sonra Evren planlanan ↔ gözlenen karşılaştırmasını yapar: bu CI'ları "
                         f"gözleyen kaynaklar ({_names(srcs)}) penceredeki öznitelik değişikliklerini bildirir "
                         "(Değişiklikler → Son 30 günde kapanan).", "info"))
    else:
        post.append(Item("Bu CI'ları gözleyen bir keşif kaynağı yok; değişiklik Evren'de gözlenemez, elle doğrulayın.",
                         "warn", True))
    post.append(Item("Yazılım ve yapılandırma dosyası değişiklikleri izlenmez; uygulama testini ekip yapar.", "info"))
    sections.append(Section("dogrulama", "Doğrulama", tuple(post)))

    # ---- geri dönüş
    back = [Item("Geri dönüş adımlarını değişikliği uygulayan ekip yazar; Evren bu adımları bilemez ve uydurmaz.",
                 "warn", True)]
    if inp.window is not None:
        back.append(Item("Geri dönüş süresi pencereye sığmalı: geri dönüş kararı için pencere içinde bir son an belirleyin.",
                         "neutral", True))
    sections.append(Section("geri-donus", "Geri dönüş", tuple(back)))

    # ---- bilinmeyenler
    unknown: list[Item] = []
    if inp.services_no_criticality:
        unknown.append(Item(f"{inp.services_no_criticality} etkilenen hizmetin iş kritikliği girilmemiş; risk düşük "
                            "görünebilir.", "warn"))
    if inp.truncated:
        unknown.append(Item("İlişki grafı sınıra ulaştı; etkilenen hizmetlerin bir kısmı hesaba girmemiş olabilir.", "warn"))
    if inp.confidence_text:
        unknown.append(Item(inp.confidence_text, "info"))
    unknown.append(Item("Kullanıcı sayısı CMDB'de yok; tahmin edilmez.", "info"))
    sections.append(Section("bilinmeyen", "Evren'in bilmedikleri", tuple(unknown)))

    return ChangePlan(title, summary, tuple(sections), notes, suggested, _servicenow(sections, summary))


def _servicenow(sections: Sequence[Section], summary: str) -> dict[str, str]:
    """ServiceNow planlama alanlarına kopyalanacak metin. Evren yazmaz; kişi kopyalar."""
    sec = {s.id: s for s in sections}

    def lines(*ids: str) -> str:
        out: list[str] = []
        for i in ids:
            if i in sec:
                out += [f"{sec[i].title}:"] + [f"- {x.text}" for x in sec[i].items]
        return "\n".join(out)

    return {
        "justification": "[Değişikliğin iş gerekçesini yazın.] " + summary,
        "implementation_plan": "\n".join(filter(None, [lines("zamanlama", "sira", "on-kontrol"),
                                                       "Uygulama adımları: [ekip yazar]"])),
        "risk_impact_analysis": lines("etki", "risk", "onay", "bilinmeyen"),
        "backout_plan": lines("geri-donus") + "\nGeri dönüş adımları: [ekip yazar]",
        "test_plan": lines("dogrulama"),
    }
