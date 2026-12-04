"""Politika görünümü ve etki provası (Z1.3, Z1.3b, ADR-0067).

* ``change_risk_view``: değişiklik politikasının panel görünümü (dondurma takvimi, onay kuralları, eşikler) ve düzenleme
  için ham bölümler.
* ``policy_sections``: öteki politikaların bölüm bölüm görünümü (okunur özet, düzenleme formu, ham değer).
* ``policy_dry_run``: değişiklik politikasında eski ve yeni politikayla yaklaşan ve süren değişikliklerin risk düzeyi ve
  onay durumu; öteki politikalarda değişen değerler (önce → sonra) ve politikaya özgü sayılar (açık görev, maruziyet
  kademesi, sahiplik onayı durumu, saklama kısaltması, açık uyarı). Yazmaz; yalnız sayı ve görülebilen değişiklik
  numarası döner.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Any

from evren_core.change_control import fmt_local
from evren_core.change_risk import LEVEL_TR, LEVELS, ChangeRiskPolicy, approval_check
from evren_core.policy_edit import POLICIES, section_diff, section_items, section_text
from evren_core.retention import CATALOG as RETENTION_CATALOG

from .change_view import MAX_CHANGES, UPCOMING, active_changes, gather, load, now_utc, resolve_cis, risk, visible, windows
from .deps import Ctx

#: Yüksek etki (onayda gerekçe ister): bu kadar değişikliğin risk düzeyi değişir ya da bu kadar yeni "onay eksik"
POLICY_HIGH_LEVELS = 10
POLICY_HIGH_MISSING = 5
#: Öteki politikalarda yüksek etki: bu kadar açık görev, CI veya uyarı etkilenir (saklama kısaltması her zaman yüksek)
POLICY_HIGH_ITEMS = 100
SAMPLES = 10
TYPE_TR = {"standard": "Standart", "normal": "Normal", "emergency": "Acil"}


def group_names(ctx: Ctx, ids: Iterable[str]) -> dict[str, str]:
    """Onaylayan grupların adları (ServiceNow destek grupları; ad gizli bilgi değil, seçim listesinde de görünür)."""
    wanted = sorted({i for i in ids if i})
    if not wanted:
        return {}
    return dict(ctx.conn.execute("SELECT sys_id, name FROM ref.sys_user_group WHERE sys_id = ANY(%s::bpchar[])",
                                 (wanted,)).fetchall())


def approval_groups(ctx: Ctx, policy: ChangeRiskPolicy) -> dict[str, list[str]]:
    """Düzey → onaylayan grup adları (kayıtta bulunmayan grup "bilinmeyen grup" olarak yazılır)."""
    names = group_names(ctx, [g for r in policy.approval.values() for g in r.groups])
    return {lv: [names.get(g, "bilinmeyen grup") for g in policy.approval[lv].groups] for lv in LEVELS}


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_json_safe(v) for v in value]
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def change_risk_view(ctx: Ctx, md: Any) -> dict[str, Any]:
    pol: ChangeRiskPolicy = md.change_risk_policy
    now = now_utc()
    names = group_names(ctx, [g for r in pol.approval.values() for g in r.groups])
    freeze = [{"name": f.name, "start": f.start.isoformat(), "end": f.end.isoformat(), "level": f.level,
               "level_tr": LEVEL_TR[f.level], "text": f"{fmt_local(f.start)} – {fmt_local(f.end)}",
               "state": "past" if f.end < now else ("active" if f.start <= now else "upcoming")}
              for f in sorted(pol.freeze, key=lambda f: f.start)]
    approval = [{"level": lv, "level_tr": LEVEL_TR[lv], "required": pol.approval[lv].required,
                 "groups": [{"sys_id": g, "name": names.get(g, "bilinmeyen grup")} for g in pol.approval[lv].groups]}
                for lv in reversed(LEVELS)]
    return {
        "freeze": freeze,
        "approval": {"levels": approval, "preapproved_types": list(pol.preapproved_types),
                     "preapproved_tr": [TYPE_TR.get(t, t) for t in pol.preapproved_types]},
        "thresholds": {"history_days": pol.history_days, "history_unauthorized": pol.history_unauthorized,
                       "history_shift": pol.history_shift, "stale_days": pol.stale_days,
                       "tolerance_minutes": pol.tolerance_minutes, "collision_shift": pol.collision_shift,
                       "type_shift": dict(pol.type_shift), "unknown": pol.unknown, "unknown_tr": LEVEL_TR[pol.unknown],
                       "no_window": pol.no_window, "no_window_tr": LEVEL_TR[pol.no_window],
                       "base": {str(k): v for k, v in sorted(pol.base.items())}},
        # Düzenleme bölüm bölüm yapılır: panel yeni değeri bu ham değerden üretir
        "raw": _json_safe({k: v for k, v in (md.change_risk or {}).items() if k != "version"}),
    }


def _evaluate(ctx: Ctx, policy: ChangeRiskPolicy, now: datetime) -> dict[str, tuple[str, str, bool]]:
    """Yaklaşan ve süren değişiklik numarası → (düzey, onay durumu, hazırlayan görebiliyor mu)."""
    changes = load(ctx, "cr.state = ANY(%(states)s) AND (coalesce(cr.work_end, cr.end_date) IS NULL "
                        "OR coalesce(cr.work_end, cr.end_date) >= %(since)s)",
                   {"states": list(UPCOMING), "since": now - timedelta(days=1)},
                   order="coalesce(cr.start_date, cr.work_start) NULLS LAST, cr.number", limit=MAX_CHANGES)
    resolve_cis(ctx, changes)
    actives = active_changes(ctx, policy, now)
    gc = gather(ctx, {c for ch in [*changes, *actives] for c in ch.cis}, policy)
    shown = {a.number for a in [*actives, *changes] if visible(a, gc, ctx)}
    aw = windows(actives, gc, now)
    out = {}
    for ch in changes:
        a, _cols, _svcs = risk(ch, gc, aw, policy, ctx, now, shown)
        out[ch.number] = (a.level, approval_check(a.level, ch.type, ch.state, ch.approval, policy).status,
                          ch.number in shown)
    return out


def _change_risk_dry_run(ctx: Ctx, before: Any, after: Any) -> dict[str, Any]:
    """Değişiklik politikası değişikliğinin etki provası. Yalnız sayı ve görülebilen değişiklik numarası döner."""
    now = now_utc()
    old = _evaluate(ctx, before.change_risk_policy, now)
    new = _evaluate(ctx, after.change_risk_policy, now)
    moved = [(n, old[n][0], new[n][0], new[n][2]) for n in new if n in old and old[n][0] != new[n][0]]
    pairs = Counter((a, b) for _n, a, b, _v in moved)
    missing_before = sum(1 for v in old.values() if v[1] == "missing")
    missing_after = sum(1 for v in new.values() if v[1] == "missing")
    samples = [{"number": n, "from": a, "from_tr": LEVEL_TR[a], "to": b, "to_tr": LEVEL_TR[b]}
               for n, a, b, v in moved if v][:SAMPLES]
    notes = []
    if moved:
        detail = ", ".join(f"{k} {LEVEL_TR[a]} → {LEVEL_TR[b]}" for (a, b), k in pairs.most_common())
        notes.append(f"Yaklaşan ve süren {len(new)} değişiklikten {len(moved)} tanesinin riski değişir ({detail}).")
    else:
        notes.append(f"Yaklaşan ve süren {len(new)} değişikliğin risk düzeyi değişmez.")
    if missing_after != missing_before:
        notes.append(f"Onay eksik değişiklik sayısı {missing_before} → {missing_after}.")
    hidden = sum(1 for _n, _a, _b, v in moved if not v)
    if hidden:
        notes.append(f"Düzeyi değişenlerden {hidden} tanesi görme yetkiniz dışında; numarası yazılmaz.")
    high = len(moved) >= POLICY_HIGH_LEVELS or missing_after - missing_before >= POLICY_HIGH_MISSING
    return {"checked": len(new), "changed": len(moved),
            "transitions": [{"from": a, "to": b, "count": k} for (a, b), k in pairs.most_common()],
            "approval_missing": {"before": missing_before, "after": missing_after},
            "samples": samples, "high": high, "notes": notes}


# ------------------------------------------------------------------ öteki politikalar (Z1.3b)
def label_of(md: Any) -> Any:
    """Satır anahtarı → Türkçe ad (yedekli grupta sınıf adı)."""
    labels = {c["name"]: c.get("label_tr") or c["name"] for c in md.classes}
    return lambda key: labels.get(key, key)


def policy_sections(md: Any, policy: str) -> list[dict[str, Any]]:
    """Politikanın bölümleri: okunur özet, düzenlenebilen alanlar (form) ve ham değer (panel yeni değeri bundan üretir)."""
    spec = POLICIES[policy]
    doc = getattr(md, spec.attribute) or {}
    names = label_of(md)
    out = []
    for sec, label in spec.sections.items():
        value = doc.get(sec)
        out.append({"id": sec, "label": label, "editable": sec in spec.form, "default": sec not in doc,
                    "form": _resolve_form(md, _json_safe(spec.form.get(sec))), "value": _json_safe(value),
                    "text": section_text(policy, sec, value, label_of=names),
                    "items": section_items(policy, sec, value, label_of=names)})
    return out


def _resolve_form(md: Any, form: Any) -> Any:
    """Form alanlarında ``class`` türü: sınıf seçimi (kökün alt sınıfları, Türkçe adlarıyla) seçim listesine çevrilir."""
    if not isinstance(form, dict):
        return form

    def fix(f: dict[str, Any]) -> dict[str, Any]:
        if f.get("type") == "sla_schedule":   # iş süresi tanımının takvimi: yürürlükteki takvimler
            return {**f, "type": "choice", "options": [[s.id, s.label] for s in md.sla_policy.schedules.values()]}
        if f.get("type") == "sla_table":      # süreç kuralı tanımlı kayıt türleri (Türkçe adlarıyla)
            tasks = md.tasks
            return {**f, "type": "choice", "options": [[t, tasks.classes[t].label_tr if t in tasks.classes else t]
                                                       for t in md.sla_policy.tables]}
        if f.get("type") == "lifecycle_os":   # işletim sistemi satırının destek bitişi: yaşam sonu kataloğundaki OS ürünleri
            return {**f, "type": "choice", "options": [[pr.id, pr.label] for pr in md.lifecycle_policy.products
                                                       if pr.kind == "os"]}
        if f.get("type") == "source_role":    # CMDB'ye alma (V1): kaynak rolleri Türkçe adlarıyla
            return {**f, "type": "choice", "options": [[r["name"], r.get("label_tr") or r["name"]]
                                                       for r in md.source_roles]}
        if f.get("type") != "class":
            return f
        root = f.get("root") or "cmdb_ci"
        names = sorted(md.hierarchy.descendants(root) | {root}) if root in md.hierarchy else []
        labels = {c["name"]: c.get("label_tr") or c["name"] for c in md.classes}
        return {**f, "type": "choice", "options": sorted(([n, labels.get(n, n)] for n in names),
                                                         key=lambda o: o[1].casefold())}
    out = dict(form)
    for key in ("fields",):
        if isinstance(out.get(key), list):
            out[key] = [fix(f) for f in out[key]]
    if isinstance(out.get("add"), dict):
        out["add"] = {**out["add"], "fields": [fix(f) for f in out["add"].get("fields", [])]}
    if isinstance(out.get("field"), dict):
        out["field"] = fix(out["field"])
    return out


def _count(ctx: Ctx, query: str, params: Any = None) -> int:
    return int(ctx.conn.execute(query, params).fetchone()[0] or 0)  # type: ignore[index]


def _priority_notes(ctx: Ctx, before: Any, after: Any, out: dict[str, Any]) -> None:
    b, a = before.priority, after.priority
    rows = dict(ctx.conn.execute("SELECT priority, count(*) FROM gov.task WHERE state = 'open' AND priority IS NOT NULL "
                                 "GROUP BY priority").fetchall())
    for n in sorted({*map(str, b.get("due_days", {})), *map(str, a.get("due_days", {}))}):
        old = next((v for k, v in b.get("due_days", {}).items() if str(k) == n), None)
        new = next((v for k, v in a.get("due_days", {}).items() if str(k) == n), None)
        if old != new:
            out["notes"].append(f"Öncelik {n}: yeni görevlerin süresi {old} → {new} gün; şu an açık {rows.get(int(n), 0)} "
                                "görevin süresi değişmez (önceliği değişen görevin süresi yalnız kısalır).")
    if any(b.get(k) != a.get(k) for k in ("impact", "urgency", "unknown_impact", "matrix", "max_depth")):
        total = sum(rows.values())
        out["notes"].append(f"Açık {total} görevin önceliği bir sonraki kural değerlendirmesinde yeniden hesaplanır.")
        out["affected"] += total


def _exposure_notes(ctx: Ctx, before: Any, after: Any, out: dict[str, Any]) -> None:
    b, a = before.exposure_policy, after.exposure_policy
    counts = dict(ctx.conn.execute("SELECT band, count(*) FROM cmdb.ci_exposure_band GROUP BY band").fetchall())
    order = ["critical", "high", "medium"]

    def eligible(band: str) -> int:
        return sum(counts.get(x, 0) for x in order[: order.index(band) + 1]) if band in order else 0
    if b.task_band != a.task_band:
        old, new = eligible(b.task_band), eligible(a.task_band)
        out["notes"].append(f"Görev açılabilecek CI sayısı {old} → {new} (yalnız sayı; kısıtlı duruş verisi gösterilmez). "
                            "Kademe yükselirse açık görevler kendi kapanış kuralıyla kapanır.")
        out["affected"] += abs(new - old)
    if b.max_tasks_per_cycle != a.max_tasks_per_cycle and a.max_tasks_per_cycle < b.max_tasks_per_cycle:
        out["notes"].append(f"Bir turda en çok {a.max_tasks_per_cycle} görev açılır; kalanlar sonraki turlara kalır.")


def _attestation_notes(ctx: Ctx, before: Any, after: Any, out: dict[str, Any]) -> None:
    from .routers.attestation import state_counts
    old, new = state_counts(ctx, before), state_counts(ctx, after)
    tr = {"expired": "süresi dolmuş", "due_soon": "süresi yaklaşan", "valid": "geçerli", "not_reviewed": "hiç onaylanmamış"}
    moved = [f"{label} {old.get(k, 0)} → {new.get(k, 0)}" for k, label in tr.items() if old.get(k, 0) != new.get(k, 0)]
    if moved:
        out["notes"].append("Sahiplik onayı durumları: " + ", ".join(moved) + ". Süresi dolanların sahiplerine görev "
                            "ve hatırlatma bir sonraki turda gider.")
        out["affected"] += abs(new.get("expired", 0) - old.get("expired", 0))
    else:
        out["notes"].append("Bugünkü onayların durumu değişmez.")


def _retention_notes(ctx: Ctx, before: Any, after: Any, out: dict[str, Any]) -> None:
    b, a = before.retention_policy, after.retention_policy
    for name, new in a.tables.items():
        old = b.tables.get(name)
        if old is None:
            continue
        label = RETENTION_CATALOG[name].label if name in RETENTION_CATALOG else name
        if (new.online_months and new.online_months < old.online_months) or \
                (new.online_days and new.online_days < old.online_days):
            unit = f"{old.online_months} → {new.online_months} ay" if new.online_months else \
                f"{old.online_days} → {new.online_days} gün"
            out["notes"].append(f"{label}: çevrimiçi süre kısalır ({unit}). Bu süreden eski dönemler bir sonraki arşiv "
                                "çalışmasında arşivlenip çevrimiçi tablodan kaldırılır; \"geçmiş bir andaki hâl\" ufku "
                                "kısalır. Geri alınamaz.")
            out["high"] = True
        if new.archive_years < old.archive_years:
            out["notes"].append(f"{label}: arşiv süresi {old.archive_years} → {new.archive_years} yıl; süresi dolan "
                                "arşivler daha erken imha edilir. Geri alınamaz.")
            out["high"] = True
    if b.months_ahead != a.months_ahead:
        out["notes"].append(f"Bölümler {a.months_ahead} ay önceden açılır (görev çalışanı saatte bir).")
    out["notes"].append("Saklama süreleri yayında veritabanına da uygulanır (arşiv aracı ve temizlik işlevleri).")


def _alert_notes(ctx: Ctx, before: Any, after: Any, out: dict[str, Any]) -> None:
    b = {r["id"]: r for r in before.alerts.get("rules", [])}
    changed = [r["id"] for r in after.alerts.get("rules", []) if b.get(r["id"]) != r]
    if changed:
        n = _count(ctx, "SELECT count(*) FROM ops.alert WHERE state <> 'resolved' AND rule = ANY(%s)", (changed,))
        out["notes"].append(f"Değişen {len(changed)} kuralın şu an açık {n} uyarısı var; koşul bir sonraki turda yeni "
                            "değerlerle değerlendirilir.")
        out["affected"] += n


def _lifecycle_counts(ctx: Ctx, md: Any) -> dict[str, int]:
    from evren_core.governance import NOT_RETIRED_SQL
    from evren_core.lifecycle import classify_sql

    pol = md.lifecycle_policy
    if not pol.enabled:
        return {}
    today = datetime.now().date()
    classes = sorted({d for c in pol.classes() if c in md.hierarchy for d in md.hierarchy.descendants(c) | {c}})
    cls_sql, params = classify_sql(md, pol.products)
    states = {p.id: p.state(today, pol.warn_months) for p in pol.products}
    out: Counter[str] = Counter()
    for pid, n in ctx.conn.execute(
            f"SELECT p, count(*) FROM (SELECT {cls_sql} AS p FROM cmdb.cmdb_ci c WHERE c.sys_class_name = ANY(%s) "  # noqa: S608  # nosec B608
            f"AND {NOT_RETIRED_SQL}) x GROUP BY p", [*params, classes]).fetchall():
        out[states.get(pid, "unknown") if pid else "unknown"] += n
    return dict(out)


def _lifecycle_notes(ctx: Ctx, before: Any, after: Any, out: dict[str, Any]) -> None:
    from evren_core.lifecycle import STATE_TR

    def _tr_lower(text: str) -> str:
        return text.replace("I", "ı").replace("İ", "i").lower()
    old, new = _lifecycle_counts(ctx, before), _lifecycle_counts(ctx, after)
    moved = [f"{_tr_lower(STATE_TR[k])} {old.get(k, 0)} → {new.get(k, 0)}" for k in ("ended", "ending", "extended",
                                                                                  "supported", "unknown")
             if old.get(k, 0) != new.get(k, 0)]
    if moved:
        out["notes"].append("CI sayıları: " + ", ".join(moved) + ". Yaşam sonu kalite kuralı bir sonraki turda "
                            "bulguları buna göre açar veya kapatır.")
        out["affected"] += abs(new.get("ended", 0) + new.get("ending", 0) - old.get("ended", 0) - old.get("ending", 0))
    else:
        out["notes"].append("Bugünkü CI'ların yaşam sonu durumu değişmez.")


def _cost_counts(ctx: Ctx, md: Any) -> tuple[int, int]:
    """Toplama giren ve başka para biriminde olduğu için girmeyen maliyetli CI sayısı."""
    from evren_core.governance import NOT_RETIRED_SQL

    cur = md.cost_policy.currency
    row = ctx.conn.execute(
        "SELECT count(*) FILTER (WHERE c.cost_cc IS NULL OR c.cost_cc = %s), count(*) FILTER (WHERE c.cost_cc <> %s) "  # noqa: S608  # nosec B608
        f"FROM cmdb.cmdb_ci c WHERE c.cost IS NOT NULL AND {NOT_RETIRED_SQL}", (cur, cur)).fetchone()
    return int(row[0]), int(row[1])


def _cost_notes(ctx: Ctx, before: Any, after: Any, out: dict[str, Any]) -> None:
    pb, pa = before.cost_policy, after.cost_policy
    start = len(out["notes"])
    if pb.currency != pa.currency:
        (old_in, _o), (new_in, new_out) = _cost_counts(ctx, before), _cost_counts(ctx, after)
        out["notes"].append(f"Para birimi {pb.currency} → {pa.currency}: toplamlara giren maliyetli CI {old_in} → "
                            f"{new_in}; {new_out} CI başka para biriminde kalır (çevrim yapılmaz, sayısı gösterilir).")
        out["affected"] += abs(new_in - old_in)
    if pb.period != pa.period:
        out["notes"].append(f"Maliyet alanındaki değerler artık {pa.period_tr.lower()} kabul edilir; değerler "
                            "değişmez, yalnız anlamı ve ekrandaki etiket değişir.")
    if pb.expected != pa.expected:
        out["notes"].append("Kapsama oranının paydası değişir (maliyeti beklenen sınıflar); toplamlar değişmez.")
    if len(out["notes"]) == start:
        out["notes"].append("Maliyet toplamları değişmez.")


def _ai_notes(ctx: Ctx, before: Any, after: Any, out: dict[str, Any]) -> None:
    """Yapay zekâ yönetişimi (ADR-0070): kapıdan geçen kullanımın değişmesi ve bekleyen öneriler."""
    from evren_core.ai_governance import USES, gate, with_grc

    today = datetime.now().date()
    pending = dict(ctx.conn.execute("SELECT ai_use, pending FROM ai.proposal_stats").fetchall())
    start = len(out["notes"])
    # GRC kayıtları her iki tarafta aynıdır; değişen yalnız politika (ör. kullanımın GRC'ye bağlanması, G1)
    pol_before, pol_after = with_grc(before.ai_policy, ctx.conn), with_grc(after.ai_policy, ctx.conn)
    for u, meta in USES.items():
        was = gate(pol_before, u, today=today, with_model=False)
        now = gate(pol_after, u, today=today, with_model=False)
        if was.allowed and not now.allowed:
            n = int(pending.get(u, 0))
            out["notes"].append(f"{meta['label']} kapıdan geçemeyecek: {now.message} Yeni öneri ve MCP çağrısı "
                                f"reddedilir; bekleyen {n} öneri karar bekler (kapı eskisini silmez).")
            out["affected"] += 1 + n
        elif now.allowed and not was.allowed:
            out["notes"].append(f"{meta['label']} kullanıma açılır: kapıdan geçer.")
            out["affected"] += 1
    before_models = {m.id for m in before.ai_policy.models}
    removed = before_models - {m.id for m in after.ai_policy.models}
    if removed:
        out["notes"].append(f"Onaylı modellerden çıkan {len(removed)} model artık öneri yapamaz.")
    if len(out["notes"]) == start:
        out["notes"].append("Kapının kararı değişmez; kapı her istekte yürürlükteki politikayla karar verir.")


def _licensing_notes(ctx: Ctx, before: Any, after: Any, out: dict[str, Any]) -> None:
    """Lisans kataloğu (ADR-0071): ürünün uyum durumu ve kullanımı nasıl değişir; katalogdan çıkan ürünün hakları."""
    from evren_core.licensing import STATUS_TR

    from .routers.licenses import _entitlements, product_compliance

    now = datetime.now().date()
    ents = _entitlements(ctx)
    old = {x["id"]: x for x in product_compliance(ctx, before, ents, now)}
    new = {x["id"]: x for x in product_compliance(ctx, after, ents, now)}
    start = len(out["notes"])
    for pid, x in new.items():
        y = old.get(pid)
        if y is None:
            out["notes"].append(f"{x['label']} kataloğa girer: {STATUS_TR[x['status']].lower()} "
                                f"(kullanım {x['used']}, hak {x['rights']}).")
            out["affected"] += 1
        elif (y["status"], y["used"], y["metric"]) != (x["status"], x["used"], x["metric"]):
            unit = x["metric_tr"].lower()
            out["notes"].append(f"{x['label']}: {STATUS_TR[y['status']].lower()} → {STATUS_TR[x['status']].lower()}; "
                                f"kullanım {y['used']} → {x['used']} {unit}, eşleşen CI {y['cis']} → {x['cis']}.")
            out["affected"] += 1
    for pid, y in old.items():
        if pid not in new:
            n = sum(1 for e in ents if e["product"] == pid and e["state"] == "active")
            out["notes"].append(f"{y['label']} katalogdan çıkar" + (f"; {n} etkin hakkı uyuma girmez (silinmez)." if n
                                                                    else "."))
            out["affected"] += 1 + n
    if len(out["notes"]) == start:
        out["notes"].append("Ürünlerin uyum durumu ve kullanımı değişmez.")


def _admission_notes(ctx: Ctx, before: Any, after: Any, out: dict[str, Any]) -> None:
    from .admission_view import admission_notes
    admission_notes(ctx, before, after, out)


_NOTES = {"admission": _admission_notes, "priority": _priority_notes, "exposure": _exposure_notes,
          "attestation": _attestation_notes,
          "retention": _retention_notes, "alerts": _alert_notes, "lifecycle": _lifecycle_notes, "cost": _cost_notes,
          "ai_governance": _ai_notes, "licensing": _licensing_notes}
_EFFECT_ONLY = {
    "trust": "Güven düzeyleri okuma anında hesaplanır: CI ayrıntısı ve Table API'nin \"yalnız doğrulanmış veri\" "
             "süzgeci yayından hemen sonra yeni değerle çalışır.",
    "redundancy": "\"Ya şöyle olursa?\" ve tek hata noktası hesapları bir sonraki çalıştırmada yeni değeri kullanır.",
}


def policy_dry_run(ctx: Ctx, before: Any, after: Any) -> dict[str, Any]:
    """Politika setinin etki provası: değişen her politika için değerler ve etkisi. Yazmaz."""
    changed = [k for k, spec in POLICIES.items() if getattr(before, spec.attribute) != getattr(after, spec.attribute)]
    out: dict[str, Any] = {"checked": 0, "changed": 0, "transitions": [], "approval_missing": {"before": 0, "after": 0},
                           "samples": [], "high": False, "notes": [], "diff": [], "affected": 0, "policies": changed}
    if "change_risk" in changed:
        out.update(_change_risk_dry_run(ctx, before, after))
    names = label_of(after)
    for pid in changed:
        spec = POLICIES[pid]
        b, a = getattr(before, spec.attribute) or {}, getattr(after, spec.attribute) or {}
        if pid != "change_risk":
            for sec, label in spec.sections.items():
                if b.get(sec) != a.get(sec):
                    out["diff"].extend({"policy": spec.label, "section": label, **d}
                                       for d in section_diff(pid, sec, b.get(sec), a.get(sec), label_of=names))
        if pid in _NOTES:
            _NOTES[pid](ctx, before, after, out)
        elif pid in _EFFECT_ONLY:
            out["notes"].append(_EFFECT_ONLY[pid])
    if not changed:
        out["notes"].append("Politika değeri değişmiyor.")
    if out["affected"] >= POLICY_HIGH_ITEMS:
        out["high"] = True
    out["notes"].append("Yayınlanınca hemen geçerli olur; değişiklik dosyası kalıcı kayıt için sürüm kontrolüne eklenir.")
    return out
