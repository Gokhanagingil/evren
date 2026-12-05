"""Platform uç noktaları: kimlik, özet, veri kaynakları, kurallar, GRC kontrolleri."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from psycopg import sql

from evren_core import controls as ctl
from evren_core import rule_center
from evren_core.governance import not_retired_sql

from ..deps import Ctx, context
from ..present import COVERAGE_ROLES

router = APIRouter(prefix="/api/v1", tags=["platform"])

_SERVER = sql.SQL("ci.sys_class_name IN (SELECT descendant FROM meta.class_closure WHERE ancestor = 'cmdb_ci_server')")
_NETGEAR = sql.SQL("ci.sys_class_name IN (SELECT descendant FROM meta.class_closure WHERE ancestor = 'cmdb_ci_netgear')")
_PROD = sql.SQL("ci.used_for = 'Production'")
#: Emekli olmayan CI (tek tanım, C1.10): kapsam sayıları, bağlandıkları liste ve GRC kontrolleri aynı CI'ları sayar
_LIVE = sql.SQL(not_retired_sql("ci"))


def _and(*parts: sql.Composable) -> sql.Composed:
    return sql.SQL(" AND ").join(parts)


def _not(part: sql.Composable) -> sql.Composed:
    return sql.SQL("NOT {}").format(part)


def _coverage_sql(flag: str) -> sql.Composed:
    """Kapsam koşulu: CI'a bu roldeki bir veri kaynağı bağlı mı? (rol adları sabit sözlükten, literal olarak)"""
    return sql.SQL("EXISTS (SELECT 1 FROM ingest.identity_link l JOIN ingest.data_source d ON d.name = l.data_source "
                   "WHERE l.ci_sys_id = ci.sys_id AND l.active AND d.role IN ({}))").format(
        sql.SQL(", ").join(sql.Literal(r) for r in COVERAGE_ROLES[flag]))


@router.get("/me")
def me(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    p = ctx.principal
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT name, label_tr FROM iam.role WHERE name = ANY(%s) ORDER BY name", (sorted(p.roles),))
        roles = [{"name": n, "label_tr": label} for n, label in cur.fetchall()]
    # Devredilen modüller (O1, ADR-0096): sekmesi gizlenir, yetenekleri kapalıdır; arayüz donmuş rotaya gidilince
    # "devredildi" bildirimini gösterir
    ho = ctx.state.settings.handover
    itsm_on = not ho.frozen("itsm")
    return {"id": p.id, "name": p.name, "mode": p.mode, "roles": roles,
            # Müşteri personeli (T1.6, ADR-0102): arayüz yalnız açık ekranları gösterir, kapalı uçları çağırmaz
            "customer": ctx.customer,
            "frozen": [m.to_json() for m in ho.frozen_modules()],
            "permissions": ctx.state.authorizer.summary(ctx.perms),
            "can": {"review_match": ctx.grant("match_queue", "review_match").allowed,
                    "read_ci": ctx.grant("cmdb_ci", "read").allowed,
                    # Veri bölümlerinin sekmeleri (Q1): koşullu okuma da yeter; yalnız platform rolü görmez
                    "see_ci": (lambda g: g.allowed or g.conditional)(ctx.grant("cmdb_ci", "read")),
                    # Politikalar ve yapay zekâ sayfası: politika rolü ya da CI okuyan (policies._need_view ile aynı)
                    "policy_view": ctx.grant("policy", "policy_draft").allowed or ctx.grant("policy", "policy_approve").allowed
                    or (lambda g: g.allowed or g.conditional)(ctx.grant("cmdb_ci", "read")),
                    "create_ci": ctx.grant("cmdb_ci", "create").allowed,
                    "license": ctx.grant("license", "read").allowed,  # Lisanslar sekmesi (Z1.6)
                    "task": itsm_on and ctx.grant("task", "read").allowed,  # Süreç kayıtları (E1.1)
                    "approve": itsm_on and ctx.grant("approval", "write").allowed,  # Onaylar (E1.3)
                    # Süreç tanımı (E1.4b): kayıt okuyan ya da şema hazırlayan/onaylayan görür
                    "process": itsm_on and (ctx.grant("task", "read").allowed or ctx.grant("schema", "schema_draft").allowed
                                or ctx.grant("schema", "schema_approve").allowed),
                    # Toplu güncelleme (Z1.4b): koşullu yazma da yeter; satır başına yetki API'de denetlenir
                    "edit_ci": ctx.grant("cmdb_ci", "write").allowed or ctx.grant("cmdb_ci", "write").conditional,
                    "attest": ctx.grant("cmdb_ci", "attest").allowed,
                    "retire": ctx.grant("cmdb_ci", "retire").allowed,
                    "system": ctx.grant("platform", "read").allowed,
                    # Olay abonelikleri (ADR-0059) ve platform ayarları: Platform operatörü yönetir
                    "ops_admin": ctx.grant("platform", "ops_admin").allowed,
                    # ServiceNow replikası (ADR-0042): görme ve yönetme
                    "replica": ctx.grant("platform", "read").allowed or ctx.grant("platform", "replica_admin").allowed,
                    "replica_admin": ctx.grant("platform", "replica_admin").allowed,
                    # Yönetim paneli (U8.2): görev kartları yetkiye göre açılır veya hangi rolün gerektiğini söyler
                    "relate": ctx.grant("cmdb_rel_ci", "create").allowed,
                    "schema_draft": ctx.grant("schema", "schema_draft").allowed,
                    "schema_approve": ctx.grant("schema", "schema_approve").allowed,
                    # Kurum politikaları (Z1.3, ADR-0067): dondurma takvimi, risk eşikleri, onay kuralları
                    "policy_draft": ctx.grant("policy", "policy_draft").allowed,
                    "policy_approve": ctx.grant("policy", "policy_approve").allowed,
                    "connector_read": ctx.grant("data_source", "connector_read").allowed,
                    "connector_admin": ctx.grant("data_source", "connector_admin").allowed,
                    "anomaly_review": ctx.grant("anomaly", "anomaly_review").allowed,
                    "iam_admin": ctx.grant("iam", "iam_admin").allowed,
                    # Kullanıcılar ve roller (U8.3): Yetki yöneticisi yönetir, Denetçi görür
                    "iam_read": ctx.grant("iam", "iam_admin").allowed or ctx.grant("audit", "audit_read").allowed,
                    "task_admin": ctx.grant("governance", "task_admin").allowed,
                    "audit_read": ctx.grant("audit", "audit_read").allowed,
                    "audit_review": ctx.grant("audit", "audit_review").allowed,
                    # Teslim denetimi (C1.8): kural istisnası, lisans hakkı, paylaşılan liste görünümü kartları
                    "rules_admin": ctx.grant("rules", "rules_admin").allowed,
                    "license_write": ctx.grant("license", "write").allowed,
                    "list_view": ctx.grant("list_view", "write").allowed,
                    # Referans verileri (C1.8b, ADR-0090): grup, konum, departman, maliyet merkezi, şirket girişi
                    "reference": ctx.grant("reference", "write").allowed,
                    # Maruziyet listesi (ADR-0062): kısıtlı veri okuyucusu (Güvenlik okuyucu, Denetçi)
                    "exposure": not ho.frozen("exposure") and ctx.grant("cmdb_ci", "read").can_see("restricted"),
                    "changes": not ho.frozen("change"), "cost": not ho.frozen("cost"),
                    # Kaynak verisi gezgini (V2, ADR-0106): doğrulanmamış kaynak verisi
                    "observation": ctx.grant("observation", "read").allowed},
            "sys_user": (lambda u: {"mapped": u is not None, "name": u["name"] if u else None})(ctx.sys_user())}


def _source_rows(ctx: Ctx) -> list[dict[str, Any]]:
    md = ctx.state.metadata
    reg = md.sources
    can_connectors = ctx.grant("data_source", "connector_read").allowed
    out = []
    with ctx.conn.cursor() as cur:
        cur.execute(
            """SELECT data_source, status, count(*) FROM ingest.source_record GROUP BY 1, 2""")
        status_counts: dict[str, dict[str, int]] = {}
        for ds, st, n in cur.fetchall():
            status_counts.setdefault(ds, {})[st] = n
        # Bağ yöntemi: ilk yükleme ve analist kararı (manual) ile kural/skor; ana sayfanın "otomatik kimlik çözümü"
        # oranı analist kararını otomatik saymaz (Q1)
        cur.execute("""SELECT data_source, count(*) FILTER (WHERE method = 'import' OR method = 'manual'),
                              count(*) FILTER (WHERE method IN ('rule', 'score')),
                              count(*) FILTER (WHERE method = 'manual') FROM ingest.identity_link
                        WHERE active GROUP BY 1""")
        rows = cur.fetchall()
        links = {ds: (a, b) for ds, a, b, _ in rows}
        manual_links = {ds: m for ds, _, _, m in rows}
        cur.execute("""SELECT data_source, kind, count(*) FROM ingest.match_candidate WHERE status = 'open'
                        GROUP BY 1, 2""")
        queue: dict[str, dict[str, int]] = {}
        for ds, kind, n in cur.fetchall():
            queue.setdefault(ds, {})[kind] = n
        cur.execute(
            """SELECT data_source, started_at, finished_at, record_count, changed_count, error_count, completed,
                      breaker_state, breaker_reasons, baseline, mode, accepted_count, reported_count,
                      reported_completed, reported_error_count, close_requested_at, notes, opened_by
                 FROM (SELECT *, row_number() OVER (PARTITION BY data_source ORDER BY started_at DESC) AS rn
                         FROM ingest.source_run) r
                WHERE rn <= 11 ORDER BY data_source, started_at DESC""")
        runs: dict[str, list[dict[str, Any]]] = {}
        for (ds, st, fin, rec, chg, err, comp, state, reasons, base, mode, acc, rep, rep_comp, rep_err, close_req,
             notes, opened_by) in cur.fetchall():
            run = {
                "started_at": st.isoformat(), "finished_at": fin.isoformat() if fin else None, "records": rec,
                "changed": chg, "errors": err, "completed": comp, "state": state or "warn", "reasons": list(reasons),
                "baseline": float(base) if base is not None else None, "mode": mode,
                # olay omurgası üzerinden gelen çalışma (ADR-0017/0020): geçidin kabul ettiği ve bağlayıcının bildirdiği
                "via_gateway": opened_by is not None, "accepted": acc if opened_by is not None else None,
                "reported": rep, "reported_completed": rep_comp, "reported_errors": rep_err,
                "closing": bool(close_req) and fin is None, "notes": notes}
            if can_connectors:  # çalışmayı açan kimlik yalnızca bağlayıcı görünürlüğü olanlara
                run["opened_by"] = opened_by
            runs.setdefault(ds, []).append(run)
        credentials: dict[str, list[dict[str, Any]]] = {}
        if can_connectors:
            cur.execute("""SELECT name, data_source, token_hint, max_records_per_minute, created_by, created_at,
                                  expires_at, last_used_at, revoked_at, revoked_by, state
                             FROM ingest.connector_credential_status ORDER BY data_source, created_at DESC""")
            for (name, ds, hint, rate, by, created, expires, used, revoked, revoked_by,
                 cstate) in cur.fetchall():
                credentials.setdefault(ds, []).append({
                    "name": name, "token_hint": hint, "per_minute": rate, "created_by": by,
                    "created_at": created.isoformat(), "expires_at": expires.isoformat(),
                    "last_used_at": used.isoformat() if used else None,
                    "revoked_at": revoked.isoformat() if revoked else None, "revoked_by": revoked_by, "state": cstate})
        instances: dict[str, list[dict[str, Any]]] = {}
        requests: dict[str, list[dict[str, Any]]] = {}
        if can_connectors:
            instances, requests = _connector_rows(cur)
    for src in md.data_sources:
        name = src["name"]
        role = reg.roles[src["role"]]
        s = reg.source(name)
        counts = status_counts.get(name, {})
        q = queue.get(name, {})
        out.append({
            "name": name, "label_tr": src["label_tr"], "role": s.role, "role_label": role.label_tr, "kind": role.kind,
            "lifecycle": s.lifecycle, "role_rank": s.role_rank, "writes_attributes": reg.writes_attributes(name),
            "may_create_ci": reg.may_create_ci(name), "product": dict(s.product), "connector": s.connector,
            "mappings": list(s.mappings), "schedule": s.schedule, "authoritative_for_tr": s.authoritative_for_tr,
            "open_question": s.open_question,
            "stats": {"records": sum(counts.values()), "linked": links.get(name, (0, 0))[1] + links.get(name, (0, 0))[0],
                      "review": q.get("review", 0), "insufficient": q.get("insufficient", 0),
                      "missing": counts.get("missing", 0), "new": 0, "manual": manual_links.get(name, 0)},
            "runs": runs.get(name, []), "breaker": (runs.get(name) or [{}])[0].get("state"),
            "credentials": credentials.get(name, []) if can_connectors else None,
            "connectors": instances.get(name, []) if can_connectors else None,
            "requests": requests.get(name, []) if can_connectors else None,
        })
    return out


REQUEST_STATUS = {"pending": "Bekliyor", "running": "Çalışıyor", "succeeded": "Tamamlandı", "failed": "Başarısız",
                  "cancelled": "İptal edildi", "rejected": "Reddedildi"}


def _iso(v: Any) -> str | None:
    return v.isoformat() if v is not None else None


def _connector_rows(cur: Any) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """Çalıştırıcının bildirdiği örnekler ve son 20 çalıştırma isteği (ADR-0021; yalnızca connector_read).

    ``available``: örnek son 3 tarama aralığı içinde, durmamış bir çalıştırıcı tarafından bildirildi.
    """
    cur.execute("""SELECT i.name, i.data_source, i.connector, i.schedule, i.schedule_mode, i.schedule_tz,
                          i.next_run_at, i.enabled, i.max_runtime_minutes, i.seen_at, i.runner_id,
                          coalesce(i.seen_at > now() - 3 * h.poll_seconds * interval '1 second'
                                   AND h.seen_at > now() - 3 * h.poll_seconds * interval '1 second'
                                   AND h.stopped_at IS NULL, false)
                     FROM ingest.connector_instance i
                     LEFT JOIN ingest.worker_heartbeat h ON h.worker_id = i.runner_id
                    ORDER BY i.data_source, i.name""")
    instances: dict[str, list[dict[str, Any]]] = {}
    for (name, ds, connector, schedule, smode, tz, next_run, enabled, runtime, seen, runner,
         available) in cur.fetchall():
        instances.setdefault(ds, []).append({
            "name": name, "connector": connector, "schedule": schedule, "schedule_mode": smode, "schedule_tz": tz,
            "next_run_at": _iso(next_run), "enabled": enabled, "max_runtime_minutes": runtime,
            "seen_at": _iso(seen), "runner": runner, "available": bool(available)})
    cur.execute("""SELECT id, data_source, instance, mode, since, origin, scheduled_for, requested_by, requested_at,
                          note, status, started_at, finished_at, run_id, exit_code, summary, result_note,
                          cancel_requested_at IS NOT NULL, from_archive_run
                     FROM (SELECT *, row_number() OVER (PARTITION BY data_source ORDER BY requested_at DESC) AS rn
                             FROM ingest.connector_run_request) r
                    WHERE rn <= 20 ORDER BY data_source, requested_at DESC""")
    requests: dict[str, list[dict[str, Any]]] = {}
    for (rid, ds, inst, mode, since, origin, slot, by, at, note, status, started, finished, run_id, rc, summary,
         result, cancel, from_archive) in cur.fetchall():
        requests.setdefault(ds, []).append({
            "id": str(rid), "instance": inst, "mode": mode, "since": _iso(since), "origin": origin,
            "scheduled_for": _iso(slot), "requested_by": by, "requested_at": at.isoformat(), "note": note,
            "status": status, "status_label": REQUEST_STATUS[status], "started_at": _iso(started),
            "finished_at": _iso(finished), "run_id": str(run_id) if run_id else None, "exit_code": rc,
            "summary": summary, "result_note": result, "cancel_requested": cancel,
            "from_archive_run": str(from_archive) if from_archive else None})
    return instances, requests


@router.get("/sources")
def sources(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    md = ctx.state.metadata
    return {"roles": [{"name": r["name"], "label_tr": r["label_tr"], "kind": r["kind"],
                       "description_tr": r.get("description_tr", ""),
                       "ci_attribute_source": bool(r.get("ci_attribute_source", True))} for r in md.source_roles],
            "sources": _source_rows(ctx),
            "can": {"connector_read": ctx.grant("data_source", "connector_read").allowed,
                    "connector_admin": ctx.grant("data_source", "connector_admin").allowed}}


@router.get("/rules")
def rules(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    return ctx.state.rules_view


# Kazanan değerin türü: kuralla, tazeleme kuralıyla veya kural yokken en güncel gözlemle (uzlaştırıcının gerekçesi)
_WINNER_KIND = """CASE WHEN w.value->>'reason' LIKE 'Kural yok%%' THEN 'none'
                       WHEN w.value->>'reason' LIKE 'Veri tazeleme kuralı:%%' THEN 'refresh' ELSE 'rule' END"""


@router.get("/rules/impact")
def rules_impact(ctx: Ctx = Depends(context),
                 days: int = Query(rule_center.DEFAULT_DAYS, ge=1, le=rule_center.MAX_DAYS)) -> dict[str, Any]:
    """Kural merkezi (K1.1, ADR-0047): her kuralın son ``days`` günde ne yaptığı ve bugünkü golden record'da hangi
    değerin hangi kuralla geldiği. Yalnızca sayı döner; kayıt içeriği yok. Sayıları kurallara ``rule_center`` eşler."""
    ctx.require("cmdb_ci", "read")
    md = ctx.state.metadata
    now = datetime.now(UTC)
    since = now - timedelta(days=days)
    with ctx.conn.cursor() as cur:
        cur.execute("""SELECT ci.sys_class_name, l.method, coalesce(l.rule_ref, ''), count(*)
                         FROM ingest.identity_link l JOIN cmdb.cmdb_ci ci ON ci.sys_id = l.ci_sys_id
                        WHERE l.decided_at >= %s GROUP BY 1, 2, 3""", (since,))
        links = cur.fetchall()
        cur.execute("""SELECT r.class_hint, count(*) FROM ingest.match_candidate m
                         JOIN ingest.source_record r ON r.data_source = m.data_source AND r.source_key = m.source_key
                        WHERE m.created_at >= %s GROUP BY 1""", (since,))
        queued = cur.fetchall()
        cur.execute(f"""SELECT ci.sys_class_name, w.key, coalesce(w.value->>'role', ''), {_WINNER_KIND},
                               substring(w.value->>'reason' FROM '^Veri tazeleme kuralı: (.+?) verisi '),
                               jsonb_array_length(coalesce(w.value->'overridden', '[]')) > 0,
                               jsonb_array_length(coalesce(w.value->'unauthorized', '[]')) > 0, count(*)
                          FROM cmdb.ci_reconciliation_state s JOIN cmdb.cmdb_ci ci ON ci.sys_id = s.ci_sys_id
                         CROSS JOIN LATERAL jsonb_each(s.winners) w
                         GROUP BY 1, 2, 3, 4, 5, 6, 7""")  # noqa: S608 — sabit ifade, kullanıcı girdisi yok
        winners = cur.fetchall()
        cur.execute("""SELECT ci.sys_class_name, c.key, count(*)
                         FROM cmdb.ci_reconciliation_state s JOIN cmdb.cmdb_ci ci ON ci.sys_id = s.ci_sys_id
                        CROSS JOIN LATERAL jsonb_each(s.conflicts) c
                        WHERE c.key <> '_dropped' GROUP BY 1, 2""")
        rejected = cur.fetchall()
        cur.execute("""SELECT rule_class, count(*) FILTER (WHERE opened_at >= %(s)s),
                              count(*) FILTER (WHERE status = 'open'),
                              count(*) FILTER (WHERE status = 'retired' AND closed_at >= %(s)s),
                              count(*) FILTER (WHERE status = 'dismissed' AND closed_at >= %(s)s),
                              count(*) FILTER (WHERE status = 'recovered' AND closed_at >= %(s)s)
                         FROM insight.staleness_case GROUP BY 1""", {"s": since})
        stale = cur.fetchall()
        cur.execute("""SELECT count(*) FILTER (WHERE state = 'active'), count(*) FILTER (WHERE state IN ('draft', 'paused'))
                         FROM insight.quality_rule""")
        q_active, q_idle = cur.fetchone()
        cur.execute("""SELECT count(*) FILTER (WHERE first_seen_at >= %(s)s), count(*) FILTER (WHERE resolved_at >= %(s)s),
                              count(*) FILTER (WHERE state = 'open'), count(*) FILTER (WHERE state = 'excepted')
                         FROM insight.finding""", {"s": since})
        f_opened, f_resolved, f_open, f_excepted = cur.fetchone()
        cur.execute("""SELECT count(*), count(*) FILTER (WHERE status = 'rejected')
                         FROM ingest.manual_relation WHERE requested_at >= %s""", (since,))
        rel_requests, rel_rejected = cur.fetchone()
        cur.execute("""SELECT verdict, count(*) FROM insight.config_change WHERE recorded_at >= %s GROUP BY 1""",
                    (since,))
        verdicts = dict(cur.fetchall())
        cur.execute("""SELECT count(*) FILTER (WHERE status = 'pending'), count(*) FILTER (WHERE status = 'active'),
                              count(*) FILTER (WHERE status IN ('revoked', 'expired') AND ended_at >= %s)
                         FROM ingest.rule_exception""", (since,))
        x_pending, x_active, x_ended = cur.fetchone()
        # Dağıtım sonrası yeniden uzlaştırma işleri (K1.5): son beş
        # Bağımlı kimlik (C1.8): yerel anahtarın yeniden yazılması aynı tabloda, ayrı kapsamla (rekey)
        cur.execute("""SELECT created_at, status, done, total, changed, failed, cardinality(classes),
                              cardinality(sources), change_files, finished_at, cardinality(rekey_classes), conflicts
                         FROM meta.rule_rollout ORDER BY created_at DESC LIMIT 5""")
        rollouts = [{"created_at": c.isoformat(), "status": st, "done": d, "total": t, "changed": ch, "failed": fl,
                     "classes": nc, "sources": ns, "change_files": list(cf or []),
                     "finished_at": fin.isoformat() if fin else None, "rekey": nr > 0, "conflicts": cn}
                    for c, st, d, t, ch, fl, nc, ns, cf, fin, nr, cn in cur.fetchall()]
    view = ctx.state.rules_view
    return {
        "days": days, "since": since.isoformat(), "generated_at": now.isoformat(),
        "identification": rule_center.identification_impact(md, links, queued),
        "reconciliation": rule_center.reconciliation_impact(md, winners, rejected),
        "staleness": rule_center.staleness_impact(md, stale),
        "quality": {"active": q_active, "idle": q_idle, "opened": f_opened, "resolved": f_resolved,
                    "open_now": f_open, "excepted": f_excepted},
        "relations": {**view["relations"], "requests": rel_requests, "rejected": rel_rejected},
        "exceptions": {"pending": x_pending, "active": x_active, "ended": x_ended},
        "rollouts": rollouts,
        "change_control": {**view["change_control"], "observed": sum(verdicts.values()),
                           **{k: int(verdicts.get(k, 0)) for k in ("authorized", "unauthorized", "pending", "suppressed")}},
    }


@router.get("/controls")
def controls(ctx: Ctx = Depends(context)) -> list[dict[str, Any]]:
    """GRC Platformu'na giden CMDB kontrolleri (``evren_core.controls``; görev çalışanının GRC'ye gönderdiğiyle aynı
    hesap, ADR-0061). Hazır kontrollere GRC'ye bağlanmış kalite kuralları ve kampanyalar eklenir. Bağımlı rolün son
    çalışması sağlıklı değilse ``inconclusive``."""
    ctx.require("cmdb_ci", "read")
    md = ctx.policy_md  # yürürlükteki politika (yapay zekâ kontrolleri yayından hemen sonra; ADR-0067)
    states = ctl.breaker_states(ctx.conn)
    frozen = ctx.state.settings.handover.frozen_controls()  # devredilen modülün kontrolü (O1, ADR-0096)
    out = [ctl.evaluate_builtin(ctx.conn, md, cid, states=states).to_dict() for cid in ctl.CATALOG if cid not in frozen]
    linked = ctx.conn.execute("SELECT control FROM gov.grc_link WHERE state <> 'retired' ORDER BY control").fetchall()
    for (key,) in linked:
        if key in ctl.CATALOG:
            continue  # hazır kontrol yukarıda
        result = ctl.evaluate(ctx.conn, md, key, states=states)
        if result is not None:
            out.append(result.to_dict())
    return out


@router.get("/summary")
def summary(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    with ctx.conn.cursor() as cur:
        cur.execute(sql.SQL("""SELECT count(*), count(*) FILTER (WHERE {s}), count(*) FILTER (WHERE {n}),
                               count(*) FILTER (WHERE ci.sys_class_name = 'cmdb_ci_vmware_instance'),
                               count(*) FILTER (WHERE {s} AND {lv} AND NOT {m}),
                               count(*) FILTER (WHERE {s} AND {lv} AND NOT {e}),
                               count(*) FILTER (WHERE {s} AND {lv} AND NOT {i})
                          FROM cmdb.cmdb_ci ci""").format(
            s=_SERVER, n=_NETGEAR, lv=_LIVE, m=_coverage_sql("monitoring"), e=_coverage_sql("security"), i=_coverage_sql("itsm")))
        total, servers, net, vms, unmon, unprot, noitsm = cur.fetchone()  # type: ignore[misc]
        cur.execute("SELECT kind, count(*) FROM ingest.match_candidate WHERE status = 'open' GROUP BY 1")
        q = dict(cur.fetchall())
        cur.execute("SELECT count(*) FROM cmdb.ci_reconciliation_state WHERE conflicts - '_dropped' <> '{}'::jsonb")
        unauth = cur.fetchone()[0]  # type: ignore[index]
        cur.execute("SELECT count(*) FROM ingest.source_record")
        records = cur.fetchone()[0]  # type: ignore[index]
        cur.execute("""SELECT count(*) FROM insight.anomaly WHERE kind = 'unauthorized_change'
                          AND status IN ('open', 'acknowledged')""")
        unauthorized_changes = cur.fetchone()[0]  # type: ignore[index]
        cur.execute("SELECT EXISTS (SELECT 1 FROM ingest.source_run WHERE notes LIKE 'sentetik%%')")
        synthetic = cur.fetchone()[0]  # type: ignore[index]
        worker = _worker_status(cur)
    return {"generated_at": datetime.now(UTC).isoformat(), "ci_count": total, "server_count": servers,
            "network_count": net, "vm_count": vms, "queue_review": q.get("review", 0),
            "queue_insufficient": q.get("insufficient", 0),
            "queue_unmatched": q.get("unmatched_shadow", 0) + q.get("unmatched_retiring", 0),
            "unmonitored": unmon, "unprotected": unprot, "not_in_itsm": noitsm, "unauthorized_attempts": unauth,
            "unauthorized_changes": unauthorized_changes,
            "records": records, "synthetic": synthetic, "worker": worker}


def _worker_status(cur: Any) -> dict[str, Any]:
    """Uzlaştırıcı çalışanının durumu ve bekleyen insan istekleri (göç 0009).

    ``state``: ``ok`` (son tarama aralığının iki katı içinde görüldü), ``stale`` (görülmüyor), ``none`` (hiç
    çalışmadı). Bekleyen istek varken çalışan yoksa arayüz uyarır.
    """
    cur.execute("""SELECT (SELECT count(*) FROM ingest.match_candidate
                            WHERE applied_at IS NULL AND status IN ('accepted', 'created_new', 'rejected')),
                          (SELECT count(*) FROM ingest.split_request WHERE status = 'pending'),
                          (SELECT count(*) FROM ingest.manual_edit WHERE status = 'pending'),
                          (SELECT count(*) FROM ingest.manual_create WHERE status = 'pending'),
                          (SELECT count(*) FROM ingest.rule_exception WHERE status IN ('active', 'revoked', 'expired')
                              AND applied <> (status = 'active' AND valid_until > now())),
                          (SELECT count(*) FROM ingest.match_candidate WHERE apply_error IS NOT NULL)
                          + (SELECT count(*) FROM ingest.rule_exception WHERE apply_error IS NOT NULL)
                          + (SELECT count(*) FROM ingest.split_request WHERE result_note LIKE 'Uygulanamadı:%%')
                          + (SELECT count(*) FROM ingest.manual_edit WHERE result_note LIKE 'Uygulanamadı:%%')
                          + (SELECT count(*) FROM ingest.manual_create WHERE result_note LIKE 'Uygulanamadı:%%')""")
    decisions, splits, edits, creates, exceptions, failed = cur.fetchone()
    cur.execute("""SELECT seen_at, poll_seconds, stopped_at IS NULL AND seen_at > now() - 2 * poll_seconds * interval '1 second'
                     FROM ingest.worker_heartbeat WHERE kind = 'requests' ORDER BY seen_at DESC LIMIT 1""")
    row = cur.fetchone()
    state = "none" if row is None else ("ok" if row[2] else "stale")
    return {"state": state, "last_seen": row[0].isoformat() if row else None,
            "poll_seconds": row[1] if row else None, "failed": failed,
            "pending": {"decisions": decisions, "splits": splits, "edits": edits, "creates": creates,
                        "exceptions": exceptions, "total": decisions + splits + edits + creates + exceptions},
            "ingest": _ingest_status(cur)}


def _ingest_status(cur: Any) -> dict[str, Any]:
    """Kafka alım tüketicileri (U2): canlı örnek sayısı, işlenen ve DLQ'ya giden kayıt (süreç başlangıcından beri).

    ``state``: ``ok`` (en az bir canlı örnek), ``stale`` (örnekler görülmüyor), ``none`` (hiç çalışmadı; Kafka'sız
    geliştirme ortamı veya alım henüz kurulmadı).
    """
    cur.execute("""SELECT count(*) FILTER (WHERE stopped_at IS NULL AND seen_at > now() - interval '60 seconds'),
                          count(*), coalesce(sum(processed), 0)::bigint, coalesce(sum(failed), 0)::bigint, max(seen_at)
                     FROM ingest.worker_heartbeat WHERE kind = 'ingest'""")
    live, total, processed, dead, seen = cur.fetchone()
    state = "none" if total == 0 else "ok" if live else "stale"
    return {"state": state, "instances": live, "processed": processed, "dead_lettered": dead,
            "last_seen": seen.isoformat() if seen else None}


@router.get("/meta/classes")
def classes(ctx: Ctx = Depends(context)) -> list[dict[str, Any]]:
    """Golden record'da kaydı olan sınıflar (filtre seçenekleri için); okunamayan sınıflar listelenmez. Koşullu okumada
    (ör. müşteri personeli, T1.6) sayılar yalnız okunabilen kayıtlardandır: envanterin toplamı sızmaz."""
    _, row_filter = ctx.listing_grant("cmdb_ci", "ci")  # hiç okuma yoksa 403
    pres = ctx.state.presenter
    where, params = (f"WHERE {row_filter[0]}", row_filter[1]) if row_filter else ("", [])
    with ctx.conn.cursor() as cur:
        # Süzgeç parçaları sözlükten ve parametreli (deps.read_filter)
        cur.execute(f"SELECT ci.sys_class_name, count(*) FROM cmdb.cmdb_ci ci {where} GROUP BY 1 ORDER BY 1",  # noqa: S608  # nosec B608
                    params)
        rows = cur.fetchall()
    return [{"name": n, "label_tr": pres.class_label(n), "count": c} for n, c in rows
            if ctx.grant(n, "read").allowed or ctx.grant(n, "read").conditional]
