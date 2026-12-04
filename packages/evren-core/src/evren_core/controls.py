"""CMDB tabanlı kontroller: GRC Platformu'na giden kontrol sonuçları (ADR-0025, ADR-0027, ADR-0061).

Üç sonuç kaynağı aynı biçimde değerlendirilir (``ControlResult``); API'deki GRC Kontrolleri sayfası ile görev
çalışanındaki GRC teslimi aynı kodu kullanır, sayfada görülen sonuç GRC'ye gidenle aynıdır:

* **Hazır kontroller** (``CMDB-01`` … ``CMDB-07``, ``YZ-01``, ``YZ-02``): kapsam (izleme, uç nokta koruması, mevcut CMDB), sahiplik, onaysız
  yapılandırma değişikliği, sahiplik onayı ve yüksek maruziyet (ADR-0062). ``CMDB-07`` kısıtlı veriden türetilir:
  yalnız sayılar gider, CI listesi kanıta girmez (``restricted``); ayrıntı güvenlik okuyucularının Maruziyet sayfasında.
* **Kalite ve uyum kuralları** (``quality:<sys_id>``, ADR-0037): kuralın son çalışması; açık bulgular istisnadır.
* **Kampanyalar** (``campaign:<sys_id>``, ADR-0036): sonuçlanmış son çalışma (görevlerin hepsi kapandı veya süre
  doldu); doğrulanmamış her CI istisnadır. Her çalışma GRC'ye bir kez gider (``period``).

Sonuç sözlüğü GRC Platformu'nunkiyle aynıdır: ``pass``, ``fail``, ``inconclusive``, ``not_applicable``. Bağımlı
kaynak rolünün son çalışması sağlıklı değilse (devre kesici ``OK`` değil veya çalışma tamamlanmadı) toplama
``partial`` olur ve sonuç ``inconclusive``'dir: eksik veriyle "başarılı" denmez (ADR-0009: kurallar ürüne değil role).

Emekli CI'lar (``install_status = 7``) kapsamdan çıkar. Örnek büyüklüğü (``sample_size``) kontrolün baktığı CI
sayısı, istisna (``exceptions``) kuraldan sapan CI sayısıdır; GRC Platformu'nun kontrol çalışmasındaki anlamla aynı.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg import sql

from .app_review import review_summary
from .governance import not_retired_sql

__all__ = ["ATTESTATION", "BUILTIN", "CATALOG", "EVIDENCE_LIMIT", "EXPOSURE", "OK_OUTCOMES", "RESULT_TR", "BuiltinControl", "ControlResult",
           "breaker_states", "evaluate", "evaluate_builtin", "evaluate_campaign", "evaluate_quality_rule",
           "parse_key"]

EVIDENCE_LIMIT = 500  # kanıt listesi üst sınırı; toplam ayrıca (``evidence_total``)
REVIEW_LIMIT = 2000  # gözden geçirme kanıtı özeti üst sınırı (kampanya kapsam sınırı en çok 20 000)
RESULT_TR = {"pass": "Başarılı", "fail": "Başarısız", "inconclusive": "Kesin değil", "not_applicable": "Uygulanamaz"}
OK_OUTCOMES = ("confirmed", "corrected", "not_applicable")  # kampanya görevi kararı: CI doğrulandı

_SERVER = "ci.sys_class_name IN (SELECT descendant FROM meta.class_closure WHERE ancestor = 'cmdb_ci_server')"
_PROD = "ci.used_for = 'Production'"
_LIVE = not_retired_sql("ci")  # emekli CI kontrol kapsamında değil (tek tanım; C1.10)


def _covered(role: str) -> str:
    """CI'a bu roldeki bir veri kaynağı bağlı mı? (rol adı sabit katalogdan, literal)."""
    return ("EXISTS (SELECT 1 FROM ingest.identity_link l JOIN ingest.data_source d ON d.name = l.data_source "  # noqa: S608
            f"WHERE l.ci_sys_id = ci.sys_id AND l.active AND d.role = {_lit(role)})")


def _lit(text: str) -> str:
    if not text.replace("_", "").isalnum():  # pragma: no cover - katalog sabit
        raise ValueError(text)
    return f"'{text}'"


@dataclass(frozen=True)
class BuiltinControl:
    id: str
    title: str
    role: str | None          # bağımlı kaynak rolü (toplama tamlığı); None: Evren'in kendi verisi
    why: str
    query_reference: str      # ServiceNow encoded query biçiminde açıklama (GRC kanıtında görünür)
    population: str           # örnek kümesi (SQL koşulu, ``ci`` takma adı)
    exception: str            # istisna koşulu (örnek kümesi içinde)
    sampled: bool = True      # False: örnek büyüklüğü anlamlı değil (ör. değişiklik olayları)


_UNAUTHORIZED = ("EXISTS (SELECT 1 FROM insight.anomaly a WHERE a.ci_sys_id = ci.sys_id "
                 "AND a.kind = 'unauthorized_change' AND a.status IN ('open', 'acknowledged'))")

BUILTIN: dict[str, BuiltinControl] = {c.id: c for c in (
    BuiltinControl("CMDB-01", "İzlenmeyen üretim sunucusu", "Monitoring",
                   "İzleme rolündeki kaynaklarda kaydı olmayan üretim sunucuları.",
                   "sys_class_nameINSTANCEOFcmdb_ci_server^used_for=Production^install_status!=7^life_cycle_stage!=End of Life"
                   "^evren.coverage.monitoring=false",
                   f"{_SERVER} AND {_PROD} AND {_LIVE}", f"NOT {_covered('Monitoring')}"),
    BuiltinControl("CMDB-02", "Uç nokta koruması olmayan sunucu", "EndpointSecurity",
                   "Uç nokta güvenliği rolündeki kaynaklarla eşleşmeyen sunucular.",
                   "sys_class_nameINSTANCEOFcmdb_ci_server^install_status!=7^life_cycle_stage!=End of Life^evren.coverage.security=false",
                   f"{_SERVER} AND {_LIVE}", f"NOT {_covered('EndpointSecurity')}"),
    BuiltinControl("CMDB-03", "Sahibi olmayan üretim CI'ı", None,
                   "Yönetişim alanı boş; sahip ataması gerekli.",
                   "sys_class_nameINSTANCEOFcmdb_ci_server^used_for=Production^install_status!=7"
                   "^life_cycle_stage!=End of Life^owned_byISEMPTY",
                   f"{_SERVER} AND {_PROD} AND {_LIVE}", "ci.owned_by IS NULL"),
    BuiltinControl("CMDB-04", "Mevcut CMDB'de kaydı olmayan sunucu (kapsam boşluğu)", "ITSM",
                   "Keşifte bulunan ama mevcut CMDB'de olmayan sunucular; gölge mod raporu.",
                   "sys_class_nameINSTANCEOFcmdb_ci_server^install_status!=7^life_cycle_stage!=End of Life^evren.coverage.itsm=false",
                   f"{_SERVER} AND {_LIVE}", f"NOT {_covered('ITSM')}"),
    BuiltinControl("CMDB-05", "Onaylı değişiklik kaydı olmadan yapılandırması değişen CI", "ChangeManagement",
                   "Keşfin gözlediği izlenen öznitelik değişikliği (RAM, CPU, işletim sistemi, seri, firmware) onaylı "
                   "bir değişiklik penceresine düşmüyor (ADR-0025).",
                   "evren.anomaly.kind=unauthorized_change^status=open",
                   "TRUE", _UNAUTHORIZED, sampled=False),
)}
ATTESTATION = BuiltinControl(
    "CMDB-06", "Sahiplik onayı geçersiz kapsamdaki CI", None,
    "Sorumlusu kaydı onaylamamış, onayın süresi dolmuş veya sorumlu reddetmiş (ADR-0027).",
    "evren.attestation.state IN (not_reviewed, expired, rejected)", "", "")
EXPOSURE = BuiltinControl(
    "CMDB-07", "Yüksek maruziyetli sunucu", "EndpointSecurity",
    "Uç nokta güvenliği verisine göre maruziyet kademesi görev eşiği ve üstünde olan sunucular (zafiyet × maruziyet; "
    "ADR-0062). Kısıtlı veri: kanıtta CI listesi yoktur, yalnız sayılar; ayrıntı güvenlik ekibindedir.",
    "sys_class_nameINSTANCEOFcmdb_ci_server^install_status!=7^life_cycle_stage!=End of Life^evren.exposure.observed=fresh", "", "")
AI_ASSESSMENT = BuiltinControl(
    "YZ-01", "Etki değerlendirmesi geçerli olmayan açık yapay zekâ kullanımı", None,
    "Açık ya da pilot durumdaki yapay zekâ kullanımının etki değerlendirmesi yok, gözden geçirme tarihi geçmiş ya da kalan "
    "riski kabul edilen düzeyin üstünde (ISO/IEC 42001 A.5.2; ADR-0070). Kapı bu kullanımı zaten durdurur; kontrol "
    "kurumun neden durduğunu görmesi içindir.",
    "evren.ai_use.state IN (enabled, pilot)^evren.ai_use.assessment=invalid", "", "")
AI_OVERSIGHT = BuiltinControl(
    "YZ-02", "Süresinde karara bağlanmayan yapay zekâ önerisi", None,
    "Yapay zekâ önerisi politikadaki sürede insan kararına bağlanmadı: öneriler birikiyor ya da gözetim işlemiyor "
    "(ISO/IEC 42001 A.6.2.6, A.9.2; ADR-0070). Kanıtta öneri numarası ve yaşı vardır, içeriği yoktur.",
    "evren.ai_proposal.status=pending^proposed_at<now-decision_days", "", "")
LICENSE = BuiltinControl(
    "LIS-01", "Hakkı kullanımı karşılamayan lisanslı ürün", "Discovery",
    "Lisans kataloğundaki ürünlerden CMDB'deki kullanımı etkin hakkı aşan ya da hakkı hiç girilmemiş olanlar "
    "(ADR-0071). Aşım kesindir: eksik veri kullanımı ancak artırır. Kanıtta ürün, ölçüt, hak, kullanım ve açık vardır; "
    "CI listesi yoktur.",
    "evren.license.status IN (over, unlicensed)", "", "")
# Bütün hazır kontroller sırasıyla (API sayfası, GRC kataloğu)
CATALOG: dict[str, BuiltinControl] = {**BUILTIN, ATTESTATION.id: ATTESTATION, EXPOSURE.id: EXPOSURE,
                                      AI_ASSESSMENT.id: AI_ASSESSMENT, AI_OVERSIGHT.id: AI_OVERSIGHT,
                                      LICENSE.id: LICENSE}


@dataclass
class ControlResult:
    """Tek kontrolün sonucu; ``to_dict`` API'nin ve GRC kanıtının biçimidir."""

    id: str
    title: str
    kind: str                                    # builtin | quality | campaign
    status: str
    why: str
    evidence: list[dict[str, Any]]
    evidence_total: int
    sample_size: int | None
    exceptions: int
    provenance: dict[str, Any]
    period: str | None = None                    # kampanya çalışması: GRC'ye bir kez gider
    severity: str | None = None                  # kalite kuralının önemi (GRC bulgu önemi)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def details(self) -> str:
        """GRC'deki test sonucu metni (başarısızlıkta zorunlu)."""
        if self.status == "inconclusive":
            dep = self.provenance.get("depends_on")
            return (f"Kesin değil: {self.title}. Kaynak verisi eksik toplandı"
                    + (f" (bağımlı kaynak: {dep})." if dep else ".") + " Sonuç kanıt olarak kullanılmamalı.")
        if self.status == "fail":
            base = f"{self.title}: {self.exceptions} istisna"
            if self.sample_size is not None:
                base += f" / {self.sample_size} incelenen"
            names = ", ".join(e.get("name") or e.get("sys_id", "") for e in self.evidence[:10])
            return f"{base}. {self.why} Örnek: {names}." if names else f"{base}. {self.why}"
        if self.status == "not_applicable":
            return f"{self.title}: incelenecek kayıt yok."
        return f"{self.title}: istisna yok" + (f" ({self.sample_size} incelenen)." if self.sample_size else ".")

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "kind": self.kind, "status": self.status, "why": self.why,
                "details": self.details, "evidence": self.evidence, "evidence_total": self.evidence_total,
                "sample_size": self.sample_size, "exceptions": self.exceptions, "provenance": self.provenance,
                "period": self.period, "severity": self.severity, **self.extra}


def parse_key(key: str) -> tuple[str, str]:
    """``CMDB-01`` → (builtin, CMDB-01); ``quality:<sys_id>``; ``campaign:<sys_id>``. Geçersizse ``ValueError``."""
    if key in CATALOG:
        return "builtin", key
    kind, _, ref = key.partition(":")
    if kind in ("quality", "campaign") and len(ref) == 32 and all(c in "0123456789abcdef" for c in ref):
        return kind, ref
    raise ValueError(f"Bilinmeyen kontrol: {key}")


def breaker_states(conn: Any) -> dict[str, str]:
    """Veri kaynağı → son çalışmanın devre kesici durumu (tamamlanmamış çalışma ``open``)."""
    rows = conn.execute("""SELECT DISTINCT ON (data_source) data_source, COALESCE(breaker_state, 'warn'), completed
                             FROM ingest.source_run ORDER BY data_source, started_at DESC""").fetchall()
    return {ds: (st if comp else "open") for ds, st, comp in rows}


def _collection(md: Any, role: str | None, states: dict[str, str]) -> tuple[str, list[str]]:
    deps = [s.name for s in md.sources.sources_in_role(role)] if role else []
    return ("complete" if all(states.get(d) == "ok" for d in deps) else "partial"), deps


def _status(collection: str, exceptions: int, sample: int | None) -> str:
    if collection != "complete":
        return "inconclusive"
    if exceptions:
        return "fail"
    return "not_applicable" if sample == 0 else "pass"


def evaluate_builtin(conn: Any, md: Any, cid: str, *, states: dict[str, str] | None = None,
                     now: datetime | None = None) -> ControlResult:
    now = now or datetime.now(UTC)
    if cid == ATTESTATION.id:
        return _attestation(conn, md, now)
    if cid == AI_ASSESSMENT.id:
        return _ai_assessment(conn, md, now)
    if cid == AI_OVERSIGHT.id:
        return _ai_oversight(conn, md, now)
    states = breaker_states(conn) if states is None else states
    if cid == EXPOSURE.id:
        return _exposure(conn, md, states, now)
    if cid == LICENSE.id:
        return _license(conn, md, states, now)
    c = BUILTIN[cid]
    collection, deps = _collection(md, c.role, states)
    # koşullar sabit katalogdan (kullanıcı girdisi yok)
    cur = conn.execute(f"""SELECT count(*), count(*) FILTER (WHERE {c.exception})
                             FROM cmdb.cmdb_ci ci WHERE {c.population}""").fetchone()  # noqa: S608  # nosec B608
    sample, exceptions = int(cur[0]), int(cur[1])
    rows = conn.execute(f"""SELECT ci.sys_id, ci.name FROM cmdb.cmdb_ci ci WHERE {c.population} AND {c.exception}
                             ORDER BY lower(ci.name), ci.sys_id LIMIT %s""", (EVIDENCE_LIMIT,)).fetchall()  # noqa: S608  # nosec B608
    evidence = [{"sys_id": a, "name": b} for a, b in rows]
    status = _status(collection, exceptions, sample if c.sampled else None)
    return ControlResult(
        c.id, c.title, "builtin", status, c.why, evidence, exceptions, sample if c.sampled else None, exceptions,
        {"source_system": "Evren", "query_reference": c.query_reference, "collection_status": collection,
         "depends_on": ", ".join(deps) or None, "evaluated_at": now.isoformat()})


def _provenance(c: BuiltinControl, now: datetime) -> dict[str, Any]:
    return {"source_system": "Evren", "query_reference": c.query_reference, "collection_status": "complete",
            "depends_on": None, "evaluated_at": now.isoformat()}


def _ai_assessment(conn: Any, md: Any, now: datetime) -> ControlResult:
    """YZ-01: açık ya da pilot kullanımlardan kapıdan (model dışında) geçemeyenler. Toplama hep tamdır (politika).
    GRC'ye bağlı kullanımda kapı GRC kaydına bakar (G1, ADR-0107); yansıma yoksa yerel değerlendirmeye."""
    from .ai_governance import USES, gate, with_grc

    pol = with_grc(md.ai_policy, conn)
    open_uses = [u for u, spec in pol.uses.items() if spec["state"] != "disabled"]
    evidence = []
    for u in open_uses:
        d = gate(pol, u, today=now.date(), with_model=False)
        if not d.allowed:
            evidence.append({"sys_id": u, "name": USES[u]["label"], "reason": d.message})
    c = AI_ASSESSMENT
    return ControlResult(c.id, c.title, "builtin", _status("complete", len(evidence), len(open_uses)), c.why, evidence,
                         len(evidence), len(open_uses), len(evidence), _provenance(c, now))


def _ai_oversight(conn: Any, md: Any, now: datetime) -> ControlResult:
    """YZ-02: politikadaki sürede karara bağlanmayan öneriler. Örnek: son 30 günün önerileri ve daha eski bekleyenler.
    Öneri içeriği okunmaz (``ai.proposal_waiting`` ve ``ai.proposal_stats`` görünümleri; göç 0068)."""
    days = md.ai_policy.decision_days
    recent = int(conn.execute("SELECT coalesce(sum(proposed_30d), 0) FROM ai.proposal_stats").fetchone()[0])
    old_waiting, overdue = conn.execute(
        """SELECT count(*) FILTER (WHERE proposed_at <= now() - interval '30 days'),
                  count(*) FILTER (WHERE proposed_at < now() - make_interval(days => %s))
             FROM ai.proposal_waiting""", (days,)).fetchone()
    rows = conn.execute("""SELECT number, kind, ai_use, proposed_at FROM ai.proposal_waiting
                            WHERE proposed_at < now() - make_interval(days => %s)
                            ORDER BY proposed_at, number LIMIT %s""", (days, EVIDENCE_LIMIT)).fetchall()
    evidence = [{"sys_id": n, "name": f"{n} ({k})", "ai_use": u, "age_days": max(0, (now - t).days)}
                for n, k, u, t in rows]
    sample = recent + int(old_waiting)
    c = AI_OVERSIGHT
    return ControlResult(c.id, c.title, "builtin", _status("complete", int(overdue), sample), c.why, evidence,
                         int(overdue), sample, int(overdue), _provenance(c, now), extra={"decision_days": days})


def _attestation(conn: Any, md: Any, now: datetime) -> ControlResult:
    """CMDB-06: sahiplik onayı kapsamındaki CI'lardan onayı geçersiz olanlar. Toplama hep tamdır."""
    pol = md.attestation_policy
    evidence: list[dict[str, Any]] = []
    sample = exceptions = 0
    if pol.enabled:
        period, params = pol.period_sql(md.hierarchy)
        q = sql.SQL("""SELECT sys_id, name, state, count(*) OVER (),
                              count(*) FILTER (WHERE state IN ('not_reviewed', 'expired', 'rejected')) OVER ()
                         FROM (SELECT x.sys_id, x.name, {state} AS state
                                 FROM (SELECT ci.*, {period} AS period_days FROM cmdb.cmdb_ci ci) x
                                WHERE x.period_days IS NOT NULL) a
                        ORDER BY (state IN ('not_reviewed', 'expired', 'rejected')) DESC, lower(name)""").format(
            state=sql.SQL(pol.state_sql("x")), period=sql.SQL(period))
        for sid, name, state, total, bad in conn.execute(q, [now, now, *params]).fetchall():
            sample, exceptions = int(total), int(bad)
            if state in ("not_reviewed", "expired", "rejected") and len(evidence) < EVIDENCE_LIMIT:
                evidence.append({"sys_id": sid, "name": name, "state": state})
    c = ATTESTATION
    return ControlResult(
        c.id, c.title, "builtin", _status("complete", exceptions, sample if pol.enabled else 0), c.why, evidence,
        exceptions, sample if pol.enabled else 0, exceptions,
        {"source_system": "Evren", "query_reference": c.query_reference, "collection_status": "complete",
         "depends_on": None, "evaluated_at": now.isoformat()})


def _exposure(conn: Any, md: Any, states: dict[str, str], now: datetime) -> ControlResult:
    """CMDB-07: taze duruş gözlemi olan canlı sunuculardan kademesi görev eşiği ve üstünde olanlar. Yalnız kademe
    görünümü okunur (düzey, puan, sayı değil); kanıt listesi boştur (kısıtlı veri, ADR-0023). Duruş kaynağı rolünün
    son çalışması sağlıklı değilse ``inconclusive``."""
    pol = md.exposure_policy
    collection, deps = _collection(md, pol.posture_role, states)
    row = conn.execute(
        f"""SELECT count(*), count(*) FILTER (WHERE gov.exposure_rank(b.band) <= gov.exposure_rank(%(band)s)),
                   count(t.sys_id), count(t.sys_id) FILTER (WHERE t.due_at < %(now)s)
              FROM cmdb.cmdb_ci ci JOIN cmdb.ci_exposure_band b ON b.ci_sys_id = ci.sys_id
              LEFT JOIN gov.task t ON t.ci_sys_id = ci.sys_id AND t.source = 'exposure' AND t.state = 'open'
             WHERE {_SERVER} AND {_LIVE} AND b.band IS NOT NULL
               AND b.observed_at > %(now)s - make_interval(days => %(age)s)""",  # noqa: S608  # nosec B608 - sabit
        {"band": pol.task_band, "age": pol.max_age_days, "now": now}).fetchone()
    sample, exceptions, open_tasks, overdue = (int(x) for x in row)
    c = EXPOSURE
    return ControlResult(
        c.id, c.title, "builtin", _status(collection, exceptions, sample), c.why, [], exceptions, sample, exceptions,
        {"source_system": "Evren", "query_reference": f"{c.query_reference}^evren.exposure.band>={pol.task_band}",
         "collection_status": collection, "depends_on": ", ".join(deps) or None, "evaluated_at": now.isoformat(),
         "restricted": True, "counts": {"open_tasks": open_tasks, "overdue_tasks": overdue},
         "threshold": pol.task_band, "max_age_days": pol.max_age_days})


def _license(conn: Any, md: Any, states: dict[str, str], now: datetime) -> ControlResult:
    """LIS-01: hakkı ya da kullanımı olan ölçülebilir ürünlerden aşım ve hakkı olmayanlar. Aşım varsa sonuç kesin
    (``fail``); yoksa veri eksik ürün varsa ``inconclusive`` (yanlış güvence verilmez). Lisans sayfasıyla aynı hesap."""
    from .licensing import entitlements, product_compliance

    products = product_compliance(conn, md, entitlements(conn), now.date(), states)
    population = [p for p in products if p["measurable"] and (p["rights"] or p["used"])]
    short = [p for p in population if p["status"] in ("over", "unlicensed")]
    unsure = [p for p in population if p["status"] == "inconclusive"]
    evidence = [{"sys_id": p["id"], "name": p["label"], "metric": p["metric_tr"], "rights": p["rights"],
                 "used": p["used"], "gap": -p["delta"], "status": p["status_tr"]} for p in short[:EVIDENCE_LIMIT]]
    status = "fail" if short else "inconclusive" if unsure else "not_applicable" if not population else "pass"
    c = LICENSE
    return ControlResult(
        c.id, c.title, "builtin", status, c.why, evidence, len(short), len(population), len(short),
        {"source_system": "Evren", "query_reference": c.query_reference,
         "collection_status": "partial" if unsure else "complete",
         "depends_on": ", ".join(p["label"] for p in unsure[:5]) or None, "evaluated_at": now.isoformat(),
         "counts": {"inconclusive": len(unsure),
                    "not_measurable": sum(1 for p in products if not p["measurable"])}})


def evaluate_quality_rule(conn: Any, md: Any, rule: str, *, states: dict[str, str] | None = None,
                          now: datetime | None = None) -> ControlResult | None:
    """Kalite/uyum kuralının son tamamlanan çalışması. Çalışmamış kural için sonuç yoktur (``None``)."""
    now = now or datetime.now(UTC)
    r = conn.execute("""SELECT name, description, dimension, severity, check_kind, params FROM insight.quality_rule
                         WHERE sys_id = %s""", (rule,)).fetchone()
    if r is None:
        return None
    name, desc, dimension, severity, check_kind, params = r
    run = conn.execute("""SELECT id, status, in_scope, finished_at, note FROM insight.quality_rule_run
                           WHERE rule = %s AND finished_at IS NOT NULL ORDER BY finished_at DESC LIMIT 1""",
                       (rule,)).fetchone()
    if run is None:
        return None
    run_id, run_status, in_scope, finished, note = run
    # Kapsam kuralları bağımlı rolün sağlığına bağlıdır; kural çalışması bunu "inconclusive" yazar
    p = params or {}
    roles = [p.get("role")] if check_kind == "not_seen_by_role" else list(p.get("roles") or []) \
        if check_kind == "coverage_gap" else []
    deps = [s.name for r in roles if isinstance(r, str) for s in md.sources.sources_in_role(r)]
    collection = {"done": "complete", "inconclusive": "partial"}.get(run_status, "error")
    # GRC'ye bağlı kural (C1.7, ADR-0088): Evren'deki istisna GRC'deki politika istisnasına (kod) dayanmalıdır. Kodsuz
    # istisna GRC'nin bilmediği bir sapmadır, istisna sayılır; kodlu istisna kanıtta koduyla ve GRC doğrulamasıyla gider.
    link = conn.execute("SELECT grc_control_id FROM gov.grc_link WHERE control = %s AND state <> 'retired'",
                        (f"quality:{rule}",)).fetchone()
    counts = conn.execute("""SELECT count(*) FILTER (WHERE state = 'open'), count(*) FILTER (WHERE state = 'excepted'),
                                    count(*) FILTER (WHERE state = 'excepted' AND grc_exception IS NULL),
                                    count(*) FILTER (WHERE state = 'open' AND exception_requested_at IS NOT NULL)
                               FROM insight.finding WHERE rule = %s AND state <> 'resolved'""", (rule,)).fetchone()
    open_n, excepted, unbacked, requested = (int(x) for x in counts)
    deviations = open_n + (unbacked if link else 0)
    rows = conn.execute("""SELECT f.ci_sys_id, ci.name, f.state, f.exception_requested_at IS NOT NULL
                             FROM insight.finding f JOIN cmdb.cmdb_ci ci ON ci.sys_id = f.ci_sys_id
                            WHERE f.rule = %s AND (f.state = 'open' OR (%s AND f.state = 'excepted'
                                                                       AND f.grc_exception IS NULL))
                            ORDER BY f.state, lower(ci.name), ci.sys_id LIMIT %s""",
                        (rule, link is not None, EVIDENCE_LIMIT)).fetchall()
    granted = exceptions_granted(conn, rule, link[0] if link else None)
    sample = max(int(in_scope or 0), open_n + excepted)  # eski çalışmadan kalan bulgu kapsamı aşmasın
    status = _status(collection, deviations, sample)
    why = desc or "Kalite ve uyum kuralının bulguları."
    if excepted:
        backed = sum(1 for g in granted if g["grc_exception"])
        why += (f" {excepted} CI istisnada" + (f"; {backed} tanesi GRC politika istisnasına dayanıyor"
                                               if link else "") + ".")
        if link and unbacked:
            why += f" GRC'de karşılığı olmayan {unbacked} istisna sapma sayıldı."
    if requested:
        why += f" {requested} bulgu için sorumlu istisna talep etti; karar bekliyor (sapma sayılır)."
    state_of = {"open": "open", "excepted": "excepted_without_grc"}
    return ControlResult(
        f"quality:{rule}", name, "quality", status, why,
        [{"sys_id": a, "name": b, "state": "exception_requested" if req else state_of[st]} for a, b, st, req in rows],
        deviations, sample, deviations,
        {"source_system": "Evren", "query_reference": f"evren.quality_rule={name}^state=open",
         "collection_status": collection, "depends_on": ", ".join(deps) or None,
         "evaluated_at": (finished or now).isoformat(), "rule_run": run_id, "dimension": dimension,
         "excepted": excepted, "excepted_without_grc": unbacked if link else None, "exception_requests": requested,
         **({"note": note} if note and collection != "complete" else {})},
        severity=severity, extra={"exceptions_granted": granted[:EVIDENCE_LIMIT]} if granted else {})


def exceptions_granted(conn: Any, rule: str, grc_control_id: int | None) -> list[dict[str, Any]]:
    """Kuralın geçerli istisnaları: CI, bitiş, veren, gerekçe, GRC kodu ve GRC'deki durumu. ``grc_verified``:
    yansımada onaylı, aynı GRC kontrolüne bağlı ve bitişi geçmemiş (``True``); yansıma yoksa ``None`` (bilinmiyor)."""
    synced = conn.execute("SELECT synced_at FROM gov.grc_exception_sync").fetchone()
    mirror = bool(synced and synced[0])
    out = []
    for ci, ci_name, until, by, note, code, g_status, g_control, g_end in conn.execute(
            """SELECT f.ci_sys_id, ci.name, f.exception_until, f.exception_by, f.exception_note, f.grc_exception,
                      e.status, e.control_id, e.end_date
                 FROM insight.finding f JOIN cmdb.cmdb_ci ci ON ci.sys_id = f.ci_sys_id
                 LEFT JOIN gov.grc_exception e ON e.code = f.grc_exception
                WHERE f.rule = %s AND f.state = 'excepted' ORDER BY lower(ci.name), ci.sys_id""", (rule,)).fetchall():
        verified = None
        if code and mirror:
            verified = (g_status == "approved" and (grc_control_id is None or g_control == grc_control_id)
                        and (g_end is None or g_end >= datetime.now(UTC).date()))
        out.append({"sys_id": ci, "name": ci_name, "until": until.isoformat() if until else None, "by": by,
                    "note": (note or "")[:300], "grc_exception": code, "grc_verified": verified,
                    "grc_status": g_status, "grc_end_date": g_end.isoformat() if g_end else None})
    return out


def evaluate_campaign(conn: Any, campaign: str, *, now: datetime | None = None) -> ControlResult | None:
    """Kampanyanın sonuçlanmış son çalışması: görevlerin hepsi kapandı veya süre doldu. Henüz sonuçlanmamışsa veya
    hiç çalışmamışsa ``None`` (gönderilecek sonuç yok). Başarısız çalışma (ör. kapsam sınırı) ``inconclusive``."""
    now = now or datetime.now(UTC)
    c = conn.execute("SELECT name, title, due_days FROM gov.campaign WHERE sys_id = %s", (campaign,)).fetchone()
    if c is None:
        return None
    name, title, due_days = c
    runs = conn.execute("""SELECT id, status, started_at, in_scope, created, already_open, unassigned, note
                             FROM gov.campaign_run WHERE campaign = %s AND status IN ('done', 'failed')
                            ORDER BY started_at DESC LIMIT 5""", (campaign,)).fetchall()
    for run_id, status, started, in_scope, created, already, unassigned, note in runs:
        # Emekliye ayrıldığı için iptal edilen görev (C1.10, göç 0093) örneklemden düşer: CI artık kapsamda değil
        tasks = conn.execute("""SELECT t.sys_id, t.state, t.outcome, t.due_at, ci.sys_id, ci.name,
                                       EXISTS (SELECT 1 FROM gov.task_event r WHERE r.task = t.sys_id
                                                  AND r.action = 'cancelled' AND r.actor = 'evren:kampanya'
                                                  AND r.detail->>'via' = 'retired') AS retired
                                  FROM gov.task t LEFT JOIN cmdb.cmdb_ci ci ON ci.sys_id = t.ci_sys_id
                                 WHERE t.source = 'campaign' AND t.source_ref = %s
                                   AND EXISTS (SELECT 1 FROM gov.task_event e WHERE e.task = t.sys_id
                                                AND e.action = 'created' AND e.detail->>'run' = %s)
                                 ORDER BY lower(ci.name), t.sys_id""", (campaign, str(run_id))).fetchall()
        deadline = started + timedelta(days=int(due_days))
        if status == "done" and any(t[1] == "open" for t in tasks) and now < deadline:
            continue  # sürüyor: önceki sonuçlanmış çalışmaya bak
        provenance = {"source_system": "Evren", "query_reference": f"evren.campaign={name}^run={run_id}",
                      "depends_on": None, "evaluated_at": now.isoformat(), "campaign_run": run_id,
                      "run_started_at": started.isoformat(), "deadline": deadline.isoformat()}
        if status == "failed":
            return ControlResult(f"campaign:{campaign}", title, "campaign", "inconclusive",
                                 f"Kampanya çalışması tamamlanamadı: {note or 'neden kaydedilmedi'}", [], 0, None, 0,
                                 {**provenance, "collection_status": "error"}, period=f"run:{run_id}")
        ok = sum(1 for t in tasks if t[1] == "done" and t[2] in OK_OUTCOMES)
        retired = sum(1 for t in tasks if t[6])
        sample = max(0, int(in_scope or 0) - retired)
        # Gözden geçirme kanıtları (C1.6, ADR-0087): kontrol listeli kampanyada her teyidin özü (kim, ne zaman, maddeler,
        # kaydın anlık görüntüsünün özeti, yapılan değişiklik sayısı)
        reviews = [review_summary(dict(zip(("sys_id", "ci_sys_id", "ci_name", "reviewer", "reviewer_name", "reviewed_at",
                                            "outcome", "checklist", "changes", "snapshot_sha256"), r, strict=True)))
                   for r in conn.execute(
                       """SELECT r.sys_id, r.ci_sys_id, ci.name, r.reviewer, u.name, r.reviewed_at, r.outcome, r.checklist,
                                 r.changes, r.snapshot_sha256
                            FROM gov.task_review r JOIN cmdb.cmdb_ci ci ON ci.sys_id = r.ci_sys_id
                            LEFT JOIN ref.sys_user u ON u.sys_id = r.reviewer_user
                           WHERE r.task = ANY(%s) ORDER BY lower(ci.name)""",
                       ([t[0] for t in tasks],)).fetchall()]
        exceptions = max(0, sample - ok)
        evidence = [{"sys_id": t[4], "name": t[5], "task": t[0],
                     "state": t[2] or ("overdue" if t[3] <= now else "open")}
                    for t in tasks if not (t[1] == "done" and t[2] in OK_OUTCOMES) and not t[6]][:EVIDENCE_LIMIT]
        why = (f"Kapsamdaki {sample} CI'ın {ok} tanesi sorumlusunca doğrulandı; doğrulanmayanlar istisnadır "
               f"(açık kalan, reddedilen, sorumlusu olmayan, önceki çalışmadan açık görevi süren).")
        if retired:
            why += f" Görev süresinde emekliye ayrılan {retired} CI'ın görevi iptal edildi; örneklemde sayılmaz."
        if reviews:
            why += (f" {len(reviews)} teyit kontrol listesiyle gözden geçirilerek verildi; her birinin kişisi, anı, "
                    "maddeleri ve kaydın anlık görüntüsünün özeti kanıttadır.")
        return ControlResult(
            f"campaign:{campaign}", title, "campaign", _status("complete", exceptions, sample), why, evidence,
            exceptions, sample, exceptions,
            {**provenance, "collection_status": "complete",
             "counts": {"created": created, "already_open": already, "unassigned": unassigned, "confirmed": ok,
                        "reviews": len(reviews), "retired": retired}},
            period=f"run:{run_id}", extra={"reviews": reviews[:REVIEW_LIMIT]} if reviews else {})
    return None


def evaluate(conn: Any, md: Any, key: str, *, states: dict[str, str] | None = None,
             now: datetime | None = None) -> ControlResult | None:
    kind, ref = parse_key(key)
    if kind == "builtin":
        return evaluate_builtin(conn, md, ref, states=states, now=now)
    if kind == "quality":
        return evaluate_quality_rule(conn, md, ref, states=states, now=now)
    return evaluate_campaign(conn, ref, now=now)
