"""Bildirim merkezi (U8.9, ADR-0040): tür kataloğu, olaydan bildirim taslağı, teslim hedefi seçimi, ileti metni.

Bildirim kişiye (``user``: sys_user), gruba (``group``: sys_user_group) veya role (``role``: evren_…) adreslenir.
Uygulama içinde her zaman görünür (okundu bilgisi kişi başına). Dış kanallar:

* **e-posta** — kişiye kendi adresine (yalnızca görev Evren kanalındaysa: ServiceNow'a teslim edilen görevi ServiceNow
  zaten bildirir), gruba grubun adresine; rol ve grup için yönlendirme (``notify.route``) ile.
* **Teams** — yönlendirmedeki hedef adı; gelen web kancası adresi çalışanın sır dosyasındadır, veritabanında yoktur.

Bu modül saftır: hangi bildirimin kime gideceğini ve iletinin metnini hesaplar; göndermez. İleride süreç uygulaması
(olay, değişiklik, talep) aynı tür kataloğuna yeni türler ekler.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

__all__ = ["APPROVER_ROLE", "EXCEPTION_NOTICE_DAYS", "EXCEPTION_ROLE", "KINDS", "PROCESS_ROLE", "SEVERITY_RANK",
           "STALENESS_ROLE", "ApprovalWait", "Draft", "ExceptionInfo", "Recipient", "Route", "SlaInfo", "StaleCandidate",
           "TaskInfo", "alert_drafts", "approval_reminder_drafts", "delivery_targets", "email_message", "exception_drafts",
           "match_assignment_drafts", "retirement_digest_drafts", "retirement_group_drafts", "retirement_owner_drafts",
           "safe_link", "sla_drafts", "task_drafts", "teams_card", "valid_email"]

#: Tür → (Türkçe ad, varsayılan önem)
KINDS: dict[str, tuple[str, str]] = {
    "task_assigned": ("Görev atandı", "info"),
    "task_reminder": ("Görevin son tarihi yaklaşıyor", "info"),
    "task_overdue": ("Görevin süresi geçti", "warning"),
    "task_escalated": ("Süresi geçen görev (tırmanma)", "warning"),
    "task_unassigned": ("Sorumlusu olmayan görev", "warning"),
    "task_transferred": ("Görev Evren'e taşındı", "info"),
    "alert_firing": ("Platform uyarısı", "warning"),
    "alert_resolved": ("Uyarı çözüldü", "info"),
    "exception_pending": ("Onay bekleyen kural istisnası", "info"),
    "exception_expiring": ("Kural istisnasının süresi doluyor", "info"),
    "exception_expired": ("Kural istisnasının süresi doldu", "warning"),
    "sla_warning": ("İş süresi dolmak üzere", "warning"),
    "sla_breached": ("İş süresi aşıldı", "critical"),
    "approval_reminder": ("Karar bekleyen onay", "info"),
    "retirement_candidates": ("Emekliye ayırma adayı CI'lar", "info"),
    "retirement_candidate_owner": ("Sahibi olduğunuz CI görülmüyor", "info"),
    "retirement_candidate_group": ("Destek grubunuzun CI'ı görülmüyor", "info"),
    "match_assigned": ("Eşleştirme kaydı atandı", "info"),
    "test": ("Sınama bildirimi", "info"),
}
SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
ESCALATION_ROLE = "evren_config_manager"
#: Kural istisnalarını açan ve onaylayan rol (``rules/rules_admin``); bildirimler bu role gider (K1.3)
EXCEPTION_ROLE = "evren_data_steward"
#: Süresi bu kadar gün içinde dolacak etkin istisna için hatırlatma
EXCEPTION_NOTICE_DAYS = 7
#: Süreç kayıtlarında atanan ve grup yoksa bildirim alan rol (E1.4); grupsuz onay satırının rolü (E1.3)
PROCESS_ROLE = "evren_itsm_agent"
APPROVER_ROLE = "evren_approver"
#: Emekliye ayırma kararını veren rol (eskime, ADR-0028); aday özetleri bu role gider (C1.9b)
STALENESS_ROLE = "evren_data_steward"
_EMAIL = re.compile(r"^[^@\s<>\"',;]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_LINK = re.compile(r"^#/[A-Za-z0-9/_=.%-]{0,200}$")


def valid_email(addr: str | None) -> bool:
    return bool(addr) and len(addr) <= 254 and bool(_EMAIL.match(addr or ""))


def safe_link(link: str | None) -> str | None:
    """Yalnızca uygulama içi bağlantı (``#/…``); diğerleri düşer."""
    return link if link and _LINK.match(link) else None


@dataclass(frozen=True)
class Draft:
    kind: str
    audience_kind: str        # user | group | role
    audience: str
    title: str
    body: str
    link: str | None
    source: str
    dedup_key: str
    severity: str = "info"
    ci: str | None = None     # ilgili CI (T1.5): müşteri personeli yalnız okuyabildiği CI'ın bildirimini görür


@dataclass(frozen=True)
class TaskInfo:
    sys_id: str
    number: str
    title: str
    due_at: datetime | None
    assignee_user: str | None
    assignee_group: str | None
    group_manager: str | None = None   # grubun yöneticisi (sys_user) — tırmanma
    ci_name: str | None = None
    ci_sys_id: str | None = None


def _trim(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _assignee(task: TaskInfo) -> tuple[str, str] | None:
    if task.assignee_user:
        return "user", task.assignee_user
    if task.assignee_group:
        return "group", task.assignee_group
    return None


def task_drafts(event_id: int, action: str, task: TaskInfo, *, due_text: str = "") -> list[Draft]:
    """Görev olayından bildirimler. ``created``/``reassigned`` → atanana; ``transferred`` (kanal devri) ve
    ``reminded`` → atanana; ``overdue`` →
    atanana ve tırmanma: grubun yöneticisine, yoksa Konfigürasyon yöneticisi rolüne. Sorumlusu olmayan görev
    Konfigürasyon yöneticisine gider. Diğer olaylar bildirim üretmez."""
    link = f"#/gorevler/{task.sys_id}"
    head = f"{task.number} · {_trim(task.title, 120)}"
    ci = f" CI: {task.ci_name}." if task.ci_name else ""
    due = f" Son tarih: {due_text}." if due_text else ""
    who = _assignee(task)
    base = f"task_event:{event_id}"
    out: list[Draft] = []

    def add(kind: str, aud: tuple[str, str], title: str, body: str, sev: str | None = None) -> None:
        out.append(Draft(kind, aud[0], aud[1], _trim(title, 200), _trim(body, 2000), link, f"task:{task.sys_id}",
                         f"{base}:{kind}:{aud[0]}:{aud[1]}", sev or KINDS[kind][1], task.ci_sys_id))

    if action in ("created", "reassigned"):
        if who:
            add("task_assigned", who, f"Size görev atandı: {head}", f"Kararınızı Evren'de verin.{ci}{due}")
        else:
            add("task_unassigned", ("role", ESCALATION_ROLE), f"Sorumlusu olmayan görev: {head}",
                f"CI'ın sahibi, yöneteni ve destek grubu yok; görevi bir kişiye veya gruba atayın.{ci}")
    elif action == "transferred" and who:  # kanal devri (A1.4): görevi ServiceNow'da görmüş olan sorumluya
        add("task_transferred", who, f"Göreviniz Evren'e taşındı: {head}",
            f"ServiceNow kaydı kapatıldı; kararınızı Evren'de verin.{ci}{due}")
    elif action == "reminded" and who:
        add("task_reminder", who, f"Son tarih yaklaşıyor: {head}", f"Görevi süresi dolmadan sonuçlandırın.{ci}{due}")
    elif action == "overdue":
        if who:
            add("task_overdue", who, f"Görevin süresi geçti: {head}", f"Görevi en kısa sürede sonuçlandırın.{ci}{due}")
        boss = ("user", task.group_manager) if task.group_manager and task.group_manager != task.assignee_user \
            else ("role", ESCALATION_ROLE)
        add("task_escalated", boss, f"Süresi geçen görev: {head}",
            ("Sorumlusu görevi zamanında sonuçlandırmadı; gerekirse yeniden atayın veya sorumluyla görüşün."
             f"{ci}{due}"))
    return out


def alert_drafts(alert_id: str, transition: str, *, title: str, detail: str, advice: str, severity: str,
                 audience: Iterable[str]) -> list[Draft]:
    """Uyarı ateşlenince ve çözülünce kuralın rollerine bildirim."""
    if transition not in ("fired", "resolved"):
        return []
    kind = "alert_firing" if transition == "fired" else "alert_resolved"
    sev = severity if transition == "fired" else "info"
    text = f"{detail} {advice}".strip() if transition == "fired" else f"Koşul kalktı. {detail}".strip()
    head = title if transition == "fired" else f"Çözüldü: {title}"
    return [Draft(kind, "role", role, _trim(head, 200), _trim(text, 2000), "#/sistem-durumu/uyarilar",
                  f"alert:{alert_id}", f"alert:{alert_id}:{transition}:{role}", sev) for role in audience]


@dataclass(frozen=True)
class ExceptionInfo:
    """Kural istisnası (K1.3): ``target`` CI adı, alan ve kaynak ya da kaynak kaydından kurulmuş kısa ad."""
    sys_id: str
    kind_label: str
    target: str
    status: str               # pending | active | expired
    requested_by: str
    days_left: int


def exception_drafts(x: ExceptionInfo) -> list[Draft]:
    """Kural istisnası bildirimleri kural yöneticisi rolüne: onay bekleyen (açan dışında biri onaylar), süresi
    ``EXCEPTION_NOTICE_DAYS`` içinde dolacak ve süresi dolan. Her durum için bir kez (``dedup_key``)."""
    head = f"{x.kind_label} · {_trim(x.target, 140)}"
    if x.status == "pending":
        kind, title = "exception_pending", f"Onay bekleyen istisna: {head}"
        body = f"{x.requested_by} açtı. Açan dışında bir kural yöneticisi onaylar veya reddeder; onaydan önce hiçbir şey değişmez."
    elif x.status == "active" and x.days_left <= EXCEPTION_NOTICE_DAYS:
        kind = "exception_expiring"
        title = f"İstisnanın süresi {max(x.days_left, 0)} gün içinde doluyor: {head}"
        body = ("Süre dolunca istisna kalkar ve kural yeniden uygulanır. Hâlâ gerekiyorsa yeni istisna açın; kalıcı bir "
                "sorunsa kuralı değiştirin.")
    elif x.status == "expired":
        kind, title = "exception_expired", f"İstisnanın süresi doldu: {head}"
        body = "İstisna kalktı; kural bu kayda yeniden uygulanıyor. Sorun sürüyorsa kaynağı düzeltin veya kuralı değiştirin."
    else:
        return []
    return [Draft(kind, "role", EXCEPTION_ROLE, _trim(title, 200), _trim(body, 2000), "#/kurallar/istisnalar",
                  f"rule_exception:{x.sys_id}", f"rule_exception:{x.sys_id}:{kind}", KINDS[kind][1])]


def retirement_digest_drafts(day: str, new: int, open_total: int) -> list[Draft]:
    """Emekliye ayırma adaylarının günlük özeti Veri sorumlusu rolüne (C1.9b). Yalnız son bir günde yeni aday çıktıysa;
    gün başına bir kez (``dedup_key``). Karar Eskime sayfasındadır; bildirim hiçbir CI'ı değiştirmez."""
    if new <= 0:
        return []
    title = f"{new} CI emekliye ayırma adayı oldu" + (f" (açık aday {open_total})" if open_total > new else "")
    body = ("Gözlemci kaynakların hiçbiri bu CI'ları uzun süredir görmüyor ve son çalışmaları sağlıklı. Eskime "
            "sayfasında her birini inceleyin: kullanılmıyorsa gerekçeyle emekliye ayırın, kullanılıyorsa koruyun. CI "
            "kendiliğinden emekliye ayrılmaz.")
    return [Draft("retirement_candidates", "role", STALENESS_ROLE, _trim(title, 200), body, "#/eskime",
                  f"staleness:digest:{day}", f"staleness:digest:{day}", KINDS["retirement_candidates"][1])]


@dataclass(frozen=True)
class StaleCandidate:
    """Emekliye ayırma adayı CI (``case_id`` insight.staleness_case satırı) ve sahibi (sys_user)."""
    case_id: str
    ci_sys_id: str
    ci_name: str
    class_label: str
    days_unseen: int
    owner: str


def retirement_owner_drafts(x: StaleCandidate) -> list[Draft]:
    """CI sahibine bilgi (C1.9b): kaynaklar CI'ı görmüyor; hâlâ kullanılıyorsa Veri sorumlusuna haber versin. Öneri
    başına bir kez (``dedup_key``). Sahip karar vermez; kararı Veri sorumlusu verir."""
    title = f"Sahibi olduğunuz CI {x.days_unseen} gündür görülmüyor: {_trim(x.ci_name, 120)}"
    body = (f"{x.class_label} kaynaklarda uzun süredir görünmüyor ve emekliye ayırma adayı oldu. Hâlâ kullanılıyorsa "
            "Veri sorumlusuna bildirin (ör. ağdan kopmuş, izleme ajanı kaldırılmış olabilir); kullanılmıyorsa bir şey "
            "yapmanız gerekmez. Karar Veri sorumlusunundur.")
    return [Draft("retirement_candidate_owner", "user", x.owner, _trim(title, 200), body, f"#/ci/{x.ci_sys_id}",
                  f"staleness_case:{x.case_id}", f"staleness_case:{x.case_id}:owner",
                  KINDS["retirement_candidate_owner"][1], x.ci_sys_id)]


def retirement_group_drafts(x: StaleCandidate, group: str) -> list[Draft]:
    """CI'ın destek grubuna bilgi (C2.2): sahibe gidenle aynı içerik, grup için. Destek grubu CI'ın hâlâ çalışıp
    çalışmadığını çoğu zaman sahipten iyi bilir. Öneri başına bir kez; karar Veri sorumlusunundur."""
    title = f"Destek grubunuzun CI'ı {x.days_unseen} gündür görülmüyor: {_trim(x.ci_name, 120)}"
    body = (f"{x.class_label} kaynaklarda uzun süredir görünmüyor ve emekliye ayırma adayı oldu. Hâlâ kullanılıyorsa "
            "Veri sorumlusuna bildirin (ör. ağdan kopmuş, izleme ajanı kaldırılmış olabilir); kullanılmıyorsa bir şey "
            "yapmanız gerekmez. Karar Veri sorumlusunundur.")
    return [Draft("retirement_candidate_group", "group", group, _trim(title, 200), body, f"#/ci/{x.ci_sys_id}",
                  f"staleness_case:{x.case_id}", f"staleness_case:{x.case_id}:group",
                  KINDS["retirement_candidate_group"][1], x.ci_sys_id)]


def match_assignment_drafts(audience_kind: str, audience: str, open_count: int, latest: int) -> list[Draft]:
    """Eşleştirme kuyruğunda atama (C2.2): atanan kişi ya da grup başına tek bildirim; toplu atamada kayıt başına
    değil. ``latest`` son atamanın anı (saniye): yeni atama olunca yeni bildirim, aynı atama için bir kez."""
    if audience_kind not in ("user", "group") or open_count < 1:
        return []
    who = "Size" if audience_kind == "user" else "Grubunuza"
    title = f"{who} atanmış {open_count} açık eşleştirme kaydı var"
    body = ("Kaynaktan gelen bu kayıtlar hangi CI olduğuna kendiliğinden karar verilemediği için kuyrukta bekliyor. "
            "Eşleştirme kuyruğunda \"Bana atananlar\" süzgeciyle açın: ya bir CI ile eşleştirin, ya yeni CI açın ya da "
            "reddedin. Karar uzlaştırmadan geçer.")
    return [Draft("match_assigned", audience_kind, audience, title, body, "#/kuyruk", f"match_assign:{audience}",
                  f"match_assign:{audience_kind}:{audience}:{int(latest)}", KINDS["match_assigned"][1])]


@dataclass(frozen=True)
class SlaInfo:
    """Süreç kaydındaki iş süresi (E1.4, ADR-0080): ``sla_id`` itsm.task_sla satırı."""
    sla_id: str
    number: str
    title: str
    label: str
    pct: int
    when: str                 # uyarıda kalan süre, ihlalde aşımın üzerinden geçen süre ("1 sa 10 dk")
    assignee_user: str | None
    assignee_group: str | None


def sla_drafts(kind: str, x: SlaInfo) -> list[Draft]:
    """İş süresi uyarısı atanana (yoksa gruba, o da yoksa Süreç uzmanı rolüne); ihlal hem atanana hem gruba. Her
    süre ve alıcı için bir kez (``dedup_key``)."""
    if kind not in ("warning", "breached"):
        return []
    k = f"sla_{kind}"
    head = f"{x.number} · {_trim(x.label, 80)}"
    if kind == "warning":
        title = f"İş süresi dolmak üzere: {head} (%{x.pct})"
        body = (f"{_trim(x.title, 300)} — {x.when} kaldı. Kaydı ilerletin; bekleniyorsa gerekçesiyle Beklemede'ye "
                "alın (süre duraklar).")
        auds = [("user", x.assignee_user)] if x.assignee_user else [("group", x.assignee_group)] if x.assignee_group else []
    else:
        title = f"İş süresi aşıldı: {head}"
        body = (f"{_trim(x.title, 300)} — hedef {x.when} önce aşıldı. Süre kayıt tamamlanana kadar işlemeye devam eder; "
                "gecikmenin nedenini iş notuna yazın.")
        auds = [a for a in (("user", x.assignee_user), ("group", x.assignee_group)) if a[1]]
    auds = auds or [("role", PROCESS_ROLE)]
    return [Draft(k, a, str(aud), _trim(title, 200), _trim(body, 2000), f"#/kayitlar/{x.number}", f"record:{x.number}",
                  f"sla:{x.sla_id}:{kind}:{a}:{aud}", KINDS[k][1]) for a, aud in auds]


@dataclass(frozen=True)
class ApprovalWait:
    """Karar bekleyen onay satırı (E1.3; hatırlatma E1.4)."""
    line_id: str
    number: str
    title: str
    group: str | None         # sys_user_group; boşsa Onaylayıcı rolündeki herkes
    hours: int


def approval_reminder_drafts(x: ApprovalWait) -> list[Draft]:
    """Politikadaki süreyi geçen onay satırı için onaylayan gruba (grupsuzsa Onaylayıcı rolüne) bir kez hatırlatma."""
    aud = ("group", x.group) if x.group else ("role", APPROVER_ROLE)
    title = f"Karar bekleyen onay: {x.number} · {_trim(x.title, 120)}"
    body = (f"Onay {x.hours} saattir karar bekliyor. İşlerim → Onaylar'dan onaylayın ya da gerekçesiyle reddedin; "
            "kayıt karar gelene kadar ilerleyemez.")
    return [Draft("approval_reminder", aud[0], aud[1], _trim(title, 200), body, "#/onaylar", f"record:{x.number}",
                  f"approval:{x.line_id}:reminder", KINDS["approval_reminder"][1])]


@dataclass(frozen=True)
class Route:
    channel: str            # email | teams
    target: str
    min_severity: str = "info"


@dataclass(frozen=True)
class Recipient:
    """Bir bildirimin dış kanal hedeflerini hesaplamak için alıcı bilgisi."""
    user_email: str | None = None
    group_email: str | None = None
    routes: Sequence[Route] = field(default_factory=tuple)
    external_task: bool = False   # görev ServiceNow'a teslim edildi (ServiceNow kendisi bildirir)


def delivery_targets(audience_kind: str, severity: str, rcpt: Recipient, *, email_on: bool,
                     teams_targets: Iterable[str]) -> list[tuple[str, str]]:
    """(kanal, hedef) listesi. Kapalı kanal ve tanımsız Teams hedefi atlanır; aynı hedef bir kez."""
    out: list[tuple[str, str]] = []
    rank = SEVERITY_RANK.get(severity, 0)
    teams = set(teams_targets)
    if email_on and audience_kind == "user" and valid_email(rcpt.user_email) and not rcpt.external_task:
        out.append(("email", str(rcpt.user_email)))
    if email_on and audience_kind == "group" and valid_email(rcpt.group_email) and not rcpt.external_task:
        out.append(("email", str(rcpt.group_email)))
    for r in rcpt.routes:
        if rank < SEVERITY_RANK.get(r.min_severity, 0):
            continue
        if r.channel == "email" and email_on and valid_email(r.target):
            out.append(("email", r.target))
        elif r.channel == "teams" and r.target in teams:
            out.append(("teams", r.target))
    seen: set[tuple[str, str]] = set()
    return [t for t in out if not (t in seen or seen.add(t))]


# ------------------------------------------------------------------------------------------------- ileti
def _url(base_url: str | None, link: str | None) -> str | None:
    link = safe_link(link)
    if not base_url or not link:
        return None
    return base_url.rstrip("/") + "/" + link


def email_message(n: Mapping[str, Any], base_url: str | None) -> tuple[str, str]:
    """(konu, düz metin gövde). HTML yok: içerik metin olarak kalır."""
    sev = {"critical": "[Kritik] ", "warning": "[Uyarı] "}.get(str(n.get("severity")), "")
    subject = _trim(f"[Evren] {sev}{n['title']}", 200).replace("\r", " ").replace("\n", " ")
    lines = [str(n["title"]), "", str(n.get("body") or "")]
    url = _url(base_url, n.get("link"))
    if url:
        lines += ["", f"Evren'de açın: {url}"]
    lines += ["", "—", "Bu ileti Evren tarafından gönderildi. Bildirimlerin hangi adrese gittiği Sistem Durumu → "
                     "Bildirimler bölümünden yönetilir."]
    return subject, "\n".join(lines)


_MD = re.compile(r"([\\`*_\[\]()#>!|~])")


def _plain(text: str) -> str:
    """Kart metninde Markdown yorumlanmasın (bağlantı veya biçim enjeksiyonu)."""
    return _MD.sub(r"\\\1", text)


def teams_card(n: Mapping[str, Any], base_url: str | None) -> dict[str, Any]:
    """Teams iş akışı (gelen web kancası) için Uyarlanabilir Kart iletisi."""
    color = {"critical": "Attention", "warning": "Warning"}.get(str(n.get("severity")), "Default")
    body: list[dict[str, Any]] = [
        {"type": "TextBlock", "text": _plain(str(n["title"])), "weight": "Bolder", "size": "Medium", "wrap": True,
         "color": color},
        {"type": "TextBlock", "text": _plain(str(n.get("body") or "")), "wrap": True},
    ]
    card: dict[str, Any] = {"type": "AdaptiveCard", "version": "1.4", "body": body,
                            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json"}
    url = _url(base_url, n.get("link"))
    if url:
        card["actions"] = [{"type": "Action.OpenUrl", "title": "Evren'de aç", "url": url}]
    return {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive",
                                                "content": card}]}
