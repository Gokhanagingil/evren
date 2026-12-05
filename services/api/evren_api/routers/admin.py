"""Yönetim paneli ve teknik belgeler (U8.2, ADR-0033).

* ``GET /api/v1/admin/attention``: kişiye düşen bekleyen işler (yalnızca yetkisi olduğu işler): eşleştirme kuyruğu,
  onay bekleyen veya taslakta kalan değişiklik setleri, sahiplik onayı süresi dolan CI'lar, eskime adayları, açık
  yetkisiz değişiklikler, devre kesicisi açık kaynaklar, süresi yaklaşan bağlayıcı kimlikleri, denetim izi (bozulmuş
  mühür, durmuş mühürleme, haftalık inceleme), sistem durumu.
  Panel bunları "Size düşen işler" olarak gösterir; her biri ilgili ekrana götürür.
* ``GET /api/v1/admin/readiness``: teslim denetimi (C1.8, ADR-0089): konfigürasyon yöneticisine teslimde gereken
  tanımlar yapılmış mı (veri kaynağı, kimlik kuralları, referans verisi, kritik roller ve dört göz, görev kanalı,
  bildirim, kalite kuralı, kampanya, kataloglar, dondurma takvimi, bekleyen setler, GRC bağları, yedek). Yalnız sayı
  döner; yönetim rollerinden biri (görev, şema, politika, yetki, platform, denetim) gerekir.
* ``GET /api/v1/docs`` ve ``GET /api/v1/docs/{ad}``: teknik belgeler (``docs/*.md``, ``docs/adr/*.md``) uygulama içinde.
  Oturum ister (mimari ve güvenlik tasarımı oturumsuz erişime açılmaz); ad yalnızca izinli biçimde ve docs altında
  çözülür (dizin dışına çıkılamaz).
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends

from evren_core.governance import not_retired_sql
from evren_core.identity import RuleSet
from evren_core.readiness import CRITICAL_ROLES, assess, summary

from ..config import REPO_ROOT
from ..deps import Ctx, context
from ..errors import ApiError
from .audit import REVIEW_EVERY, SEAL_LAG
from .system import system_status

router = APIRouter(prefix="/api/v1", tags=["admin"])

DOCS = REPO_ROOT / "docs"
DOC_NAME = re.compile(r"^(?:adr/)?[0-9A-Za-z][0-9A-Za-z.-]{0,120}$")


def _item(iid: str, label: str, count: int, href: str, hint: str, tone: str = "warn") -> dict[str, Any]:
    return {"id": iid, "label": label, "count": count, "href": href, "hint": hint, "tone": tone}


_READINESS_GRANTS = (("governance", "task_admin"), ("schema", "schema_draft"), ("schema", "schema_approve"),
                     ("policy", "policy_draft"), ("iam", "iam_admin"), ("platform", "read"), ("audit", "audit_read"))


@router.get("/admin/readiness")
def readiness(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Teslim denetimi (C1.8, ADR-0089): tanımlar yapılmış mı? Yalnız sayılar; kararı ``evren_core.readiness`` verir."""
    if not any(ctx.grant(r, o).allowed for r, o in _READINESS_GRANTS):
        raise ApiError(403, "yetki_yok", "Teslim denetimi yönetim rollerine açıktır.")
    md, pol = ctx.state.metadata, ctx.policy_md
    v: dict[str, Any] = {}
    with ctx.conn.cursor() as cur:
        cur.execute("""SELECT count(*) FILTER (WHERE lifecycle = 'active'), count(*) FILTER (WHERE lifecycle = 'shadow')
                         FROM ingest.data_source WHERE active AND kind NOT IN ('manual', 'platform')""")
        v["sources_active"], v["sources_shadow"] = cur.fetchone()
        cur.execute("""WITH s AS (SELECT name FROM ingest.data_source WHERE active AND lifecycle = 'active'
                                     AND kind NOT IN ('manual', 'platform')),
                            last AS (SELECT DISTINCT ON (r.data_source) r.data_source, r.breaker_state
                                       FROM ingest.source_run r JOIN s ON s.name = r.data_source
                                      WHERE r.completed ORDER BY r.data_source, r.started_at DESC)
                       SELECT count(*) FILTER (WHERE last.data_source IS NULL),
                              count(*) FILTER (WHERE last.breaker_state IS NOT NULL AND last.breaker_state <> 'ok')
                         FROM s LEFT JOIN last ON last.data_source = s.name""")
        v["sources_never_ran"], v["sources_unhealthy"] = cur.fetchone()
        cur.execute("""SELECT count(*) FILTER (WHERE state = 'active'),
                              count(*) FILTER (WHERE state = 'active' AND expires_at < now() + interval '30 days')
                         FROM ingest.connector_credential_status""")
        v["credentials_active"], v["credentials_expiring"] = cur.fetchone()
        cur.execute("""SELECT count(*) FROM ingest.data_source d WHERE d.active AND d.lifecycle = 'active'
                          AND d.kind NOT IN ('manual', 'platform')
                          AND NOT EXISTS (SELECT 1 FROM ingest.connector_credential_status c
                                           WHERE c.data_source = d.name AND c.state = 'active')""")
        v["credentials_expired_in_use"] = cur.fetchone()[0]
        cur.execute(f"SELECT sys_class_name FROM cmdb.cmdb_ci WHERE {not_retired_sql('')} GROUP BY 1")  # noqa: S608  # nosec B608
        ruleset = RuleSet.from_metadata(md.identification, md.hierarchy)
        v["classes_without_rule"] = sorted(c for (c,) in cur.fetchall()
                                           if c in md.hierarchy and ruleset.for_class(c) is None)
        v["groups"] = cur.execute("SELECT count(*) FROM ref.sys_user_group").fetchone()[0]
        v["users"] = cur.execute("SELECT count(*) FROM ref.sys_user").fetchone()[0]
        # Üst şirket zincirinde döngü (R1.2): kendine başvuru göçle engelli; uzun döngü burada sayılır (en çok 50 adım)
        v["company_cycles"] = cur.execute("""
            WITH RECURSIVE w(start, cur, depth) AS (
                SELECT sys_id, parent, 1 FROM ref.core_company WHERE parent IS NOT NULL
                UNION ALL
                SELECT w.start, c.parent, w.depth + 1 FROM w JOIN ref.core_company c ON c.sys_id = w.cur
                 WHERE c.parent IS NOT NULL AND w.cur <> w.start AND w.depth < 50)
            SELECT count(DISTINCT start) FROM w WHERE cur = start""").fetchone()[0]
        # Kritik roller: doğrudan ya da kapsayan rolle (iam.role_contains) verilmiş, süresi dolmamış atamalar
        contains: dict[str, set[str]] = {}
        for role, inner in cur.execute("SELECT role, contains FROM iam.role_contains").fetchall():
            contains.setdefault(role, set()).add(inner)

        def expand(role: str, seen: set[str] | None = None) -> set[str]:
            seen = seen if seen is not None else set()
            if role in seen:
                return seen
            seen.add(role)
            for r in contains.get(role, ()):
                expand(r, seen)
            return seen

        holders: dict[str, set[str]] = {}
        for principal, role in cur.execute("""SELECT principal_type || ':' || principal_id, role FROM iam.principal_role
                                               WHERE expires_at IS NULL OR expires_at > now()""").fetchall():
            for r in expand(role):
                holders.setdefault(r, set()).add(principal)
        # Entra'da rol belirteçteki uygulama rolünden de gelir (veritabanında atama yok): son 90 günde başarılı oturum
        # açanların rolleri de sayılır (giriş olayı rolleri taşır; ADR-0089)
        for principal, role in cur.execute(
                """SELECT DISTINCT principal, jsonb_array_elements_text(detail -> 'roles') FROM audit.security_event
                    WHERE action = 'login' AND decision = 'allow' AND at > now() - interval '90 days'
                      AND jsonb_typeof(detail -> 'roles') = 'array'""").fetchall():
            for r in expand(role):
                holders.setdefault(r, set()).add(principal)
        v["roles_held"] = {r: len(holders.get(r, ())) for r in CRITICAL_ROLES}
        v["schema_people"] = len(holders.get("evren_schema_designer", set()) | holders.get("evren_schema_approver", set()))
        row = cur.execute("""SELECT label_tr FROM gov.task_channel WHERE is_default AND lifecycle <> 'retired'
                              ORDER BY name LIMIT 1""").fetchone()
        v["default_channel"] = row[0] if row else None
        v["routes_active"] = cur.execute("SELECT count(*) FROM notify.route WHERE active").fetchone()[0]
        v["rules_active"], v["rules_draft"] = cur.execute(
            """SELECT count(*) FILTER (WHERE state = 'active'), count(*) FILTER (WHERE state = 'draft')
                 FROM insight.quality_rule""").fetchone()
        v["campaigns_active"] = cur.execute("SELECT count(*) FROM gov.campaign WHERE state = 'active'").fetchone()[0]
        v["sets_draft"], v["sets_in_review"], v["sets_approved"] = cur.execute(
            """SELECT count(*) FILTER (WHERE state = 'draft'), count(*) FILTER (WHERE state = 'in_review'),
                      count(*) FILTER (WHERE state = 'approved') FROM meta.schema_change_set""").fetchone()
        v["grc_links"] = cur.execute("SELECT count(*) FROM gov.grc_link WHERE state = 'active'").fetchone()[0]
        v["grc_controls"] = cur.execute("SELECT count(*) FROM gov.grc_control WHERE present").fetchone()[0]
        for kind, key in (("base", "backup_age_days"), ("drill", "drill_age_days")):
            row = cur.execute("""SELECT extract(day FROM now() - max(finished_at))::int FROM ops.backup_event
                                  WHERE kind = %s AND status = 'ok'""", (kind,)).fetchone()
            v[key] = row[0] if row else None
    v["lifecycle_products"] = len(pol.lifecycle_policy.products)
    v["os_entries"] = len(pol.normalization_policy.operating_systems)
    v["freeze_periods"] = len(pol.change_risk_policy.freeze)
    results = assess(v)
    return {"items": results, "summary": summary(results)}


@router.get("/admin/attention")
def attention(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Kişinin karar vermesi veya ilgilenmesi gereken bekleyen işler; yetkisi olmayan iş listelenmez."""
    items: list[dict[str, Any]] = []
    me = ctx.principal.audit_id
    with ctx.conn.cursor() as cur:
        if ctx.grant("match_queue", "review_match").allowed:
            cur.execute("SELECT count(*) FROM ingest.match_candidate WHERE status = 'open'")
            n = cur.fetchone()[0]
            if n:
                items.append(_item("queue", "Eşleştirme kuyruğunda karar bekleyen kayıt", n, "#/kuyruk",
                                   "Evren bu kayıtları emin olamadığı için size soruyor."))
            user = ctx.sys_user()
            if user:  # F1-29: kişiye veya grubuna atanmış açık kayıtlar
                cur.execute("""SELECT count(*) FROM ingest.match_candidate WHERE status = 'open'
                                  AND (assigned_user = %s OR assigned_group IN (
                                       SELECT "group" FROM ref.sys_user_grmember WHERE "user" = %s))""",
                            (user["sys_id"], user["sys_id"]))
                n = cur.fetchone()[0]
                if n:
                    items.append(_item("queue_assigned", "Size atanan eşleştirme kaydı", n, "#/kuyruk",
                                       "Kuyrukta \"Atama: Bana atananlar\" süzgeciyle görünür.", "bad"))
            cur.execute("""SELECT count(*) FROM insight.finding WHERE state = 'open'
                             AND coalesce((details->>'identity_only')::boolean, false)""")
            n = cur.fetchone()[0]
            if n:  # P1.2 (ADR-0046): kapsam bulgusu sahibine gitmedi; kuyruk kararıyla kapanır
                items.append(_item("coverage_identity", "Eşleştirme bekleyen kapsam bulgusu", n, "#/saglik/bulgular",
                                   "Kaynak bu CI'ları büyük olasılıkla tanıyor ama eşleşmemiş; kuyruk kararı verilince "
                                   "bulgu kendiliğinden kapanır."))
        if ctx.grant("schema", "schema_approve").allowed:
            cur.execute("SELECT count(*) FROM meta.schema_change_set s WHERE state = 'in_review' AND created_by <> %s "
                        "AND NOT "
                        "EXISTS (SELECT 1 FROM meta.schema_change c WHERE c.change_set = s.sys_id "
                        "AND c.operation = 'set_policy')", (me,))
            n = cur.fetchone()[0]
            if n:
                items.append(_item("schema_review", "Onayınızı bekleyen değişiklik seti", n, "#/sema",
                                   "Veri modeli değişikliği; hazırlayan kişi kendi setini onaylayamaz."))
            cur.execute("SELECT count(*) FROM meta.schema_change_set s WHERE state = 'approved' AND NOT "
                        "EXISTS (SELECT 1 FROM meta.schema_change c WHERE c.change_set = s.sys_id "
                        "AND c.operation = 'set_policy')")
            n = cur.fetchone()[0]
            if n:
                items.append(_item("schema_publish", "Yayımlanmayı bekleyen onaylı değişiklik seti", n, "#/sema",
                                   "Yayın, sürüm kontrolüne eklenecek değişiklik dosyasını üretir.", "info"))
        if ctx.grant("policy", "policy_approve").allowed:
            # Kurum politikaları (Z1.3, ADR-0067): onay bekleyen ve yayımlanmayı bekleyen politika setleri
            cur.execute("SELECT count(*) FROM meta.schema_change_set s WHERE state = 'in_review' AND created_by <> %s "
                        "AND "
                        "EXISTS (SELECT 1 FROM meta.schema_change c WHERE c.change_set = s.sys_id "
                        "AND c.operation = 'set_policy')", (me,))
            n = cur.fetchone()[0]
            if n:
                items.append(_item("policy_review", "Onayınızı bekleyen politika değişikliği", n, "#/sema",
                                   "Dondurma takvimi, risk eşiği veya onay kuralı; hazırlayan kişi kendi setini "
                                   "onaylayamaz."))
            cur.execute("SELECT count(*) FROM meta.schema_change_set s WHERE state = 'approved' AND "
                        "EXISTS (SELECT 1 FROM meta.schema_change c WHERE c.change_set = s.sys_id "
                        "AND c.operation = 'set_policy')")
            n = cur.fetchone()[0]
            if n:
                items.append(_item("policy_publish", "Yayımlanmayı bekleyen onaylı politika değişikliği", n, "#/sema",
                                   "Yayınlanınca hemen yürürlüğe girer.", "info"))
        if ctx.grant("schema", "schema_draft").allowed:
            cur.execute("SELECT count(*) FROM meta.schema_change_set WHERE state = 'draft' AND created_by = %s", (me,))
            n = cur.fetchone()[0]
            if n:
                items.append(_item("schema_draft", "Taslakta bıraktığınız değişiklik seti", n, "#/sema",
                                   "Onaya göndermediğiniz sürece hiçbir etkisi yoktur.", "info"))
        if ctx.grant("cmdb_ci", "retire").allowed:
            cur.execute("""SELECT count(*) FROM insight.staleness_case
                            WHERE status = 'open' AND stage = 'candidate'""")
            n = cur.fetchone()[0]
            if n:
                items.append(_item("staleness", "Emekliye ayırma adayı", n, "#/eskime",
                                   "Gözlemci kaynakların hiçbiri uzun süredir görmüyor; emekliye ayırın veya koruyun."))
        if ctx.grant("anomaly", "anomaly_review").allowed:
            # Bütün anomali türleri (Z1.8, ADR-0073): yetkisiz değişiklik, kaynak hacmi sapması, emekli CI'ın yeniden
            # görülmesi, reddedilen sahiplik onayı; her biri açıklaması ve kök neden ipuçlarıyla Anomaliler sekmesinde
            from evren_core.anomaly_explain import KIND_TR
            cur.execute("SELECT kind, count(*) FROM insight.anomaly WHERE status = 'open' GROUP BY 1 ORDER BY 2 DESC")
            byk = cur.fetchall()
            n = sum(c for _k, c in byk)
            if n:
                items.append(_item("anomalies", "İncelenmemiş anomali", n, "#/anomaliler",
                                   ", ".join(f"{KIND_TR.get(k, k)} {c}" for k, c in byk) +
                                   ". Her birinde olası neden ve ne yapılacağı yazar.", "bad"))
        if ctx.grant("data_source", "connector_admin").allowed:
            # Belirteç özeti içermeyen görünüm (göç 0018); API ham kimlik tablosunu okuyamaz
            cur.execute("""SELECT count(*) FROM ingest.connector_credential_status
                            WHERE state = 'active' AND expires_at < now() + interval '14 days'""")
            n = cur.fetchone()[0]
            if n:
                items.append(_item("credentials", "Süresi 14 gün içinde dolacak bağlayıcı kimliği", n, "#/kaynaklar",
                                   "Süresi dolan kimlikle bağlayıcı veri gönderemez; yenisini verin."))
            cur.execute("""SELECT count(*) FROM ingest.data_source d
                            WHERE d.lifecycle IN ('active', 'shadow', 'retiring')
                              AND (SELECT breaker_state FROM ingest.source_run r WHERE r.data_source = d.name
                                    AND r.finished_at IS NOT NULL ORDER BY r.finished_at DESC LIMIT 1) = 'open'""")
            n = cur.fetchone()[0]
            if n:
                items.append(_item("breaker", "Devre kesicisi açık veri kaynağı", n, "#/kaynaklar",
                                   "Son çalışma eksik veya şüpheli; o çalışmada yıkıcı işlem yapılmadı.", "bad"))
        if ctx.grant("iam", "iam_admin").allowed:
            # Süresi yaklaşan rol atamaları (yetkili roller süreli verilir; ADR-0034)
            cur.execute("""SELECT count(*) FROM iam.principal_role
                            WHERE expires_at > now() AND expires_at < now() + interval '14 days'""")
            n = cur.fetchone()[0]
            if n:
                items.append(_item("grants", "Süresi 14 gün içinde dolacak rol ataması", n, "#/kullanicilar/suresi-yaklasan",
                                   "Süre dolunca rol kendiliğinden düşer; gerekiyorsa gerekçeyle yenileyin.", "info"))
    if user_ := ctx.sys_user():
        # Yönetişim görevleri (U8.4): kişiye veya grubuna atanan açık görevler; süresi geçenler önce
        row = ctx.conn.execute(
            """SELECT count(*), count(*) FILTER (WHERE due_at < now()), count(*) FILTER (WHERE priority <= 2)
                 FROM gov.task
                WHERE state = 'open' AND (assignee_user = %s OR assignee_group IN
                      (SELECT "group" FROM ref.sys_user_grmember WHERE "user" = %s))""",
            (user_["sys_id"], user_["sys_id"])).fetchone()
        if row and row[0]:
            # Kritik veya yüksek öncelikli olanlar (taşıdığı hizmetin kritikliği; P1.4) ve süresi geçenler söylenir
            notes = [f"{row[2]} tanesi kritik veya yüksek öncelikli" if row[2] else "",
                     f"{row[1]} tanesinin süresi geçti" if row[1] else ""]
            late = "; ".join(n for n in notes if n)
            items.append(_item("tasks", "Size atanmış açık görev", row[0], "#/gorevler",
                               "Kararınızı Evren'de verin; ServiceNow'daki kaydı Evren kapatır."
                               + (f" ({late})" if late else ""), "bad" if row[1] or row[2] else "warn"))
    if ctx.grant("governance", "task_admin").allowed:
        row = ctx.conn.execute(
            """SELECT count(*) FILTER (WHERE delivery_status = 'failed' OR external_closed),
                      count(*) FILTER (WHERE assignee_basis = 'unassigned')
                 FROM gov.task WHERE state = 'open'""").fetchone()
        if row[0]:
            items.append(_item("task_attention", "Teslim edilemeyen veya ServiceNow'da kararsız kapatılan görev", row[0],
                               "#/gorevler/dikkat", "Kanalı denetleyin veya sorumluyla görüşün.", "warn"))
        failed = ctx.conn.execute("""SELECT count(DISTINCT campaign) FROM gov.campaign_run
                                      WHERE status = 'failed' AND started_at > now() - interval '7 days'""").fetchone()[0]
        if failed:
            items.append(_item("campaign_failed", "Son yedi günde çalışması başarısız olan kampanya", failed,
                               "#/gorevler/kampanyalar", "Kapsam sınırı aşıldı veya koşul geçersiz; kampanyayı açıp nedenini okuyun.",
                               "warn"))
        q_fail, q_triage = ctx.conn.execute(
            """SELECT (SELECT count(DISTINCT rule) FROM insight.quality_rule_run
                        WHERE status IN ('failed', 'inconclusive') AND started_at > now() - interval '7 days'
                          AND id IN (SELECT max(id) FROM insight.quality_rule_run GROUP BY rule)),
                      (SELECT count(*) FROM insight.finding WHERE state = 'open' AND triage)""").fetchone()
        if q_triage:
            items.append(_item("finding_triage", "Sorumlusu görevi reddeden bulgu", q_triage, "#/saglik/bulgular/ayiklama",
                               "Sorumlu \"bu benim değil\" dedi; CI'ın sahibini düzeltin veya bulguyu yeniden açın.", "warn"))
        if q_fail:
            items.append(_item("rule_failed", "Son çalışması başarısız veya sonuçsuz kural", q_fail, "#/saglik/kurallar",
                               "Bulgu sınırı aşıldı, koşul geçersiz veya bağlı kaynak sağlıksız; kuralı açıp nedenini okuyun.",
                               "warn"))
        if row[1]:
            items.append(_item("task_unassigned", "Sorumlusu olmayan görev", row[1], "#/gorevler/atanmamis",
                               "CI'ın sahibi, yöneteni ve destek grubu yok; görevi bir kişiye veya gruba atayın.", "info"))
    if ctx.grant("platform", "read").allowed:
        # Platform uyarıları (ADR-0040): etkin uyarılar; onaylanmamış kritikler önce
        crit, other, unacked = ctx.conn.execute(
            """SELECT count(*) FILTER (WHERE severity = 'critical'), count(*) FILTER (WHERE severity <> 'critical'),
                      count(*) FILTER (WHERE acked_by IS NULL) FROM ops.alert WHERE state = 'firing'""").fetchone()
        if crit:
            items.append(_item("alerts_critical", "Kritik platform uyarısı", crit, "#/sistem-durumu/uyarilar",
                               "Bir servis yanıt vermiyor, veri akışı durdu veya denetim izi bozuk; ayrıntı ve öneri "
                               "uyarıda.", "bad"))
        if other:
            items.append(_item("alerts", "Etkin platform uyarısı", other, "#/sistem-durumu/uyarilar",
                               f"{unacked} uyarı henüz onaylanmadı." if unacked else "Hepsi onaylandı; koşul kalkınca "
                               "kendiliğinden çözülür.", "warn"))
    write = ctx.grant("cmdb_ci", "write")
    if write.allowed or write.conditional or ctx.grant("match_queue", "review_match").allowed \
            or ctx.grant("anomaly", "anomaly_review").allowed:
        # Yapay zekâ önerileri (ADR-0043): kararı verebileceğiniz bekleyen öneriler (kendi önerileriniz hariç); karar
        # yetkisi öneri listesindekiyle aynı hesap (koşullu yazma ve anomali incelemesi dahil; C1.10)
        from .proposals import _can_decide
        rows = ctx.conn.execute(
            """SELECT p.kind, p.target, c.sys_class_name FROM ai.proposal p
                 LEFT JOIN cmdb.cmdb_ci c ON p.kind = 'ci_update' AND c.sys_id = p.target
                WHERE p.status = 'pending' AND p.proposed_by <> %s ORDER BY p.proposed_at DESC LIMIT 500""",
            (ctx.principal.audit_id,)).fetchall()
        n = sum(1 for kind, target, cls in rows if _can_decide(ctx, kind, cls, target))
        if n:
            items.append(_item("proposals", "Karar bekleyen yapay zekâ önerisi", n, "#/oneriler",
                               "Ajanın önerdiği CI değişikliği, eşleştirme kararı veya anomali incelemesi; gerekçesini "
                               "okuyup kabul edin veya reddedin.", "info"))
    if ctx.grant("platform", "replica_admin").allowed:
        # ServiceNow replikası (ADR-0042): onay bekleyen toplu itme, karar bekleyen kayıt
        held, conflicts = ctx.conn.execute(
            """SELECT (SELECT candidates FROM sync.replica_run WHERE status = 'held' LIMIT 1),
                      (SELECT count(*) FROM sync.sn_ci_map WHERE state IN ('conflict', 'error')
                          OR (state = 'pending_push' AND shadow_verdict IN ('conflict', 'error')))""").fetchone()
        if held:
            items.append(_item("replica_held", "ServiceNow'a toplu itme onay bekliyor", held, "#/replika",
                               "Değişiklik sayısı tur sınırını aştı; listeyi gözden geçirip onaylayın.", "bad"))
        if conflicts:
            items.append(_item("replica_conflicts", "ServiceNow replikasında karar bekleyen kayıt", conflicts,
                               "#/replika", "ServiceNow kaydı beklenenden başka bir kayıtla eşleştirdi veya yazılamadı."))
    if ctx.grant("audit", "audit_read").allowed:
        # Denetim izi (ADR-0039): bozulmuş mühür, durmuş mühürleme, haftalık inceleme (CIS 8.11)
        failed, last_end, last_review = ctx.conn.execute(
            """SELECT (SELECT count(*) FROM audit.seal_check WHERE NOT ok AND checked_at > now() - interval '30 days'),
                      (SELECT max(period_end) FROM audit.seal), (SELECT max(reviewed_at) FROM audit.review)""").fetchone()
        if failed:
            items.append(_item("audit_seal_failed", "Doğrulanamayan denetim izi mührü (son 30 gün)", failed,
                               "#/denetim/butunluk", "Kayıtlar mühürlendikten sonra değişmiş olabilir; dönemi inceleyin "
                               "ve bulgu olarak kaydedin.", "bad"))
        if last_end is not None and datetime.now(UTC) - last_end > SEAL_LAG:
            items.append(_item("audit_seal_lag", "Denetim izi mühürlenmiyor", 1, "#/sistem-durumu",
                               "Son mühür iki saatten eski; görev çalışanının çalıştığını denetleyin."))
        if ctx.grant("audit", "audit_review").allowed and (
                last_review is None or datetime.now(UTC) - last_review > REVIEW_EVERY):
            items.append(_item("audit_review_due", "Haftalık denetim izi incelemesi", 1, "#/denetim/incelemeler",
                               "Son yedi günün olaylarını ve mühür doğrulamasını gözden geçirip kayda geçirin.", "info"))
    if ctx.grant("cmdb_ci", "attest").allowed and (user := ctx.sys_user()):
        from .attestation import summary as attestation_summary  # döngüsel içe aktarmayı önlemek için burada
        mine = attestation_summary(ctx).get("mine") or {}
        n = int(mine.get("expired", 0)) + int(mine.get("not_reviewed", 0)) + int(mine.get("due_soon", 0))
        if n:
            items.append(_item("attestation", "Onayınızı bekleyen CI", n, "#/sahiplik-onayi",
                               f"{user['name']} olarak sorumlu olduğunuz CI'lar; süresi dolan ve hiç onaylanmamış olanlar."))
    if ctx.grant("platform", "read").allowed:
        status = system_status(ctx)
        if status["overall"] in ("warn", "bad"):
            bad = [c["label"] for c in status["components"] if c["state"] == status["overall"]]
            items.append(_item("system", f"Sistem durumu: {status['overall_label'].lower()}", len(bad),
                               "#/sistem-durumu", ", ".join(bad[:4]), "bad" if status["overall"] == "bad" else "warn"))
    order = {"bad": 0, "warn": 1, "info": 2}
    items.sort(key=lambda i: (order[i["tone"]], -i["count"]))
    return {"items": items}


def _title(path: Any) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return path.stem


@router.get("/docs")
def list_docs(_ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Teknik belgelerin listesi (ad ve başlık)."""
    docs = [{"name": p.stem, "title": _title(p)} for p in sorted(DOCS.glob("[0-9]*.md"))]
    adrs = [{"name": f"adr/{p.stem}", "title": _title(p)} for p in sorted((DOCS / "adr").glob("[0-9]*.md"))]
    return {"docs": docs, "adrs": adrs}


@router.get("/docs/{name:path}")
def get_doc(name: str, _ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Bir teknik belgenin Markdown metni. Ad: ``06-guvenlik``, ``adr/0031-...``, ``adr/README``."""
    if not DOC_NAME.fullmatch(name) or ".." in name:
        raise ApiError(400, "gecersiz_belge", "Belge adı geçersiz.")
    path = (DOCS / f"{name}.md").resolve()
    if DOCS.resolve() not in path.parents or not path.is_file():
        raise ApiError(404, "bulunamadi", "Belge bulunamadı.")
    text = path.read_text(encoding="utf-8")
    return {"name": name, "title": _title(path), "markdown": text, "base": "adr" if name.startswith("adr/") else ""}
