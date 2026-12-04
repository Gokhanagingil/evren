"""Metadata değişiklik setleri (F1-11, ADR-0015): taslak → gönderildi → onaylandı → yayınlandı.

Yetki: hazırlama ``schema/schema_draft`` (Şema tasarımcısı), onay/ret/yayın ``schema/schema_approve`` (Şema
onaylayıcı). Hazırlayan onaylayamaz ve reddedemez (API + veritabanı kısıtı + tetikleyici, göç 0011).

Doğrulama her geçişte, çalışan metadata'nın ÜZERİNE yayınlanmış ama henüz dağıtılmamış setler uygulanarak yapılır;
böylece çakışan iki set aynı anda yayınlanamaz. Yayın, ``metadata/changes/`` altına PR ile eklenecek değişiklik
dosyasını üretir; dağıtımda ``load_metadata`` uygular (YAML doğruluk kaynağı kalır, kural 6).

Önceki sürüme dönüş (K1.4, ADR-0047): yalnız kural işlemlerinden oluşan setin tersi yayında saklanır; "geri alma
taslağı" bu ters işlemlerden yeni bir taslak açar (yine prova, dört göz, yayın). Aynı kurala daha sonra yayımlanan
başka bir set dokunduysa geri alma reddedilir: en yeniden eskiye geri alınır.
Politika setleri (Z1.3, ADR-0067): yalnız ``set_policy`` işlemlerinden oluşur (başka işlemle karışmaz); hazırlama
``policy/policy_draft``, onay ve yayın ``policy/policy_approve`` (Politika yöneticisi, Konfigürasyon yöneticisi). Şema
izinleri politika setini, politika izinleri şema setini açmaz. Yayınlanan politika hemen yürürlüğe girer
(``policy_state``); dosya yine PR ile eklenir.
"""
from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from evren_core.changeset import (
    FIELD_TYPES,
    LIFECYCLE_TR,
    OP_TR,
    OPERATIONS,
    POLICY_OPERATIONS,
    PROCESS_OPERATIONS,
    RELATION_OPERATIONS,
    RULE_OPERATIONS,
    SENSITIVITIES,
    TRANSITIONS,
    Change,
    ChangeError,
    apply_changes,
    describe,
    inverse_changes,
    parse_changes,
    render_change_file,
    rule_target,
)
from evren_core.handover import message as handover_message
from evren_core.model_view import model_view
from evren_core.normalize import ascii_fold
from evren_core.relations import ENFORCEMENT_HELP, ENFORCEMENT_TR, RelationRules

from ..deps import Ctx, context, require_csrf
from ..errors import ApiError
from ..idempotency import remember, replay, request_hash
from ..policy_view import policy_dry_run
from ..rule_preview import rule_dry_run

router = APIRouter(prefix="/api/v1/schema", tags=["şema"])

STATE_TR = {"draft": "Taslak", "in_review": "Onay bekliyor", "approved": "Onaylandı", "published": "Yayınlandı",
            "rejected": "Reddedildi"}
_ID = re.compile(r"^[0-9a-f]{32}$")


class ChangeItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str = Field(max_length=40)
    table: str = Field(min_length=1, max_length=80)
    element: str | None = Field(default=None, max_length=80)
    payload: dict[str, Any] = Field(default_factory=dict)


class ChangeSetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=3, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    changes: list[ChangeItem] = Field(min_length=1, max_length=50)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = Field(default=None, max_length=2000)


def _valid_id(set_id: str) -> None:
    if not _ID.match(set_id):
        raise ApiError(400, "gecersiz_kimlik", "Değişiklik seti kimliği 32 haneli küçük harf onaltılık olmalı.")


def _changes_of(cur: Any, set_id: str) -> list[Change]:
    cur.execute("""SELECT operation, target_table, target_element, payload FROM meta.schema_change
                    WHERE change_set = %s ORDER BY sequence""", (set_id,))
    return [Change(op, t, e, p) for op, t, e, p in cur.fetchall()]


def _family(changes: list[Change]) -> str:
    """``policy``: yalnız politika işlemi; ``schema``: öteki işlemler. Karışık set reddedilir (yetki ayrımı)."""
    policy = [c.op in POLICY_OPERATIONS for c in changes]
    if policy and all(policy):
        return "policy"
    if any(policy):
        raise ApiError(422, "karisik_set", "Politika değişikliği başka işlemlerle aynı sete konamaz; ayrı set açın.")
    return "schema"


def _perm(family: str, step: str) -> tuple[str, str]:
    return ("policy", f"policy_{step}") if family == "policy" else ("schema", f"schema_{step}")


def _need(ctx: Ctx, family: str, step: str) -> None:
    ctx.require(*_perm(family, step))


def _can(ctx: Ctx, family: str, step: str) -> bool:
    return ctx.grant(*_perm(family, step)).allowed


def _need_some_draft(ctx: Ctx) -> None:
    """İçerik okunmadan önce: hazırlama izninin hiçbiri yoksa 403 (doğrulama iletisi de verilmez)."""
    if not (_can(ctx, "schema", "draft") or _can(ctx, "policy", "draft")):
        ctx.require("schema", "schema_draft")


def _set_family(ctx: Ctx, set_id: str) -> str:
    _valid_id(set_id)
    ops = [r[0] for r in ctx.conn.execute("SELECT operation FROM meta.schema_change WHERE change_set = %s",
                                          (set_id,)).fetchall()]
    return "policy" if ops and all(op in POLICY_OPERATIONS for op in ops) else "schema"


def _effective_metadata(ctx: Ctx, cur: Any, *, exclude: str | None = None) -> Any:
    """Çalışan metadata + yayınlanmış ama bu sürümde henüz uygulanmamış setler (yayın sırasıyla)."""
    md = ctx.state.metadata
    applied = ctx.state.applied_change_files
    cur.execute("""SELECT sys_id, artifact_name FROM meta.schema_change_set
                    WHERE state = 'published' AND sys_id IS DISTINCT FROM %s ORDER BY published_on, sys_id""", (exclude,))
    for sid, name in cur.fetchall():
        if name not in applied:
            md = apply_changes(md, _changes_of(cur, sid))
    return md


def _frozen_guard(ctx: Ctx, changes: list[Change]) -> None:
    """Devredilen modülün işlemi (O1, ADR-0096): süreç tanımı ve donmuş modülün politikası değiştirilemez (410)."""
    handover = ctx.state.settings.handover
    for c in changes:
        module = handover.module_of_op(c.op) or (handover.module_of_policy(str(c.table)) if c.op == "set_policy"
                                                 else None)
        if module is not None:
            raise ApiError(410, "devredildi", handover_message(module))


def _validate(ctx: Ctx, cur: Any, changes: list[Change], *, exclude: str | None = None) -> tuple[Any, dict[str, Any]]:
    _frozen_guard(ctx, changes)
    try:
        base = _effective_metadata(ctx, cur, exclude=exclude)
    except ChangeError as exc:  # pragma: no cover - yayınlanmış setler birbirini bozamaz (her yayında doğrulanır)
        return None, {"ok": False, "errors": [f"Bekleyen yayın uygulanamadı: {e}" for e in exc.errors]}
    try:
        result = apply_changes(base, changes)
    except ChangeError as exc:
        return None, {"ok": False, "errors": exc.errors, "checked_at": datetime.now(UTC).isoformat()}
    return result, {"ok": True, "errors": [], "checked_at": datetime.now(UTC).isoformat()}


def _impact(ctx: Ctx, cur: Any, changes: list[Change]) -> list[dict[str, Any]]:
    """İşlem başına etki: kaç CI, hangi kaynak, sahipsiz kalabilecek öznitelik (yaklaşık, yayın öncesi)."""
    md = ctx.state.metadata
    out: list[dict[str, Any]] = []
    for c in changes:
        item: dict[str, Any] = {"change": describe(c), "notes": []}
        if c.op in ("add_field", "modify_field", "deprecate_field") and c.table in md.class_map:
            classes = [n for n in md.class_map if c.table in md.hierarchy.ancestors(n)]
            cur.execute("SELECT count(*) FROM cmdb.cmdb_ci WHERE sys_class_name = ANY(%s)", (classes,))
            item["ci_count"] = cur.fetchone()[0]
            if c.op == "add_field":
                item["notes"].append("Yeni JSONB alanı: DDL yok, mevcut CI'lar değişmez; değer kaynak eşlemesine "
                                     "veya elle girişe eklenince dolar.")
            if c.op == "deprecate_field" and c.element:
                cur.execute("SELECT count(*) FROM cmdb.cmdb_ci WHERE sys_class_name = ANY(%s) AND class_attributes ? %s",
                            (classes, c.element))
                item["with_value"] = cur.fetchone()[0]
                item["notes"].append(f"{item['with_value']} CI'da değer var; değerler kalır, alan düzenlenemez olur.")
            if c.op == "modify_field" and c.payload.get("choice") is True and c.element:
                # Serbest metin → seçim listesi (M1.5, F1-48): bugünkü yazımlar silinmez
                cur.execute("""SELECT count(*), count(DISTINCT class_attributes->>%s) FROM cmdb.cmdb_ci
                                WHERE sys_class_name = ANY(%s) AND coalesce(class_attributes->>%s, '') <> ''""",
                            (c.element, classes, c.element))
                n, distinct = cur.fetchone()
                item["with_value"], item["distinct_values"] = n, distinct
                item["notes"].append(f"{n} CI'da {distinct} farklı yazım var. Yazımlar silinmez: listeye alınanlar ve "
                                     "eşlenenler dağıtımdan sonra liste değerine çevrilir, kalanlar Değer listeleri → "
                                     "Liste dışı değerler'de görünür.")
            if c.op == "modify_field" and "sensitivity" in c.payload:
                item["notes"].append("Hassasiyet değişir: okuma izni bu düzeyin altında kalan roller alanı göremez.")
        elif c.op in ("set_source_lifecycle", "add_data_source"):
            item["notes"].append("Gölge kaynak değer yazmaz ve CI açmaz; kapsam ve uyum Gölge Mod Raporu'nda ölçülür."
                                 if c.op == "add_data_source" else
                                 "Dağıtımdan sonra uzlaştırıcı bu kaynağa bağlı CI'ları kendiliğinden yeniden uzlaştırır; "
                                 "ilerleme setin sayfasında görünür (K1.5).")
            if c.op == "set_source_lifecycle" and c.element:
                cur.execute("SELECT count(DISTINCT ci_sys_id) FROM ingest.identity_link WHERE data_source = %s AND active",
                            (c.element,))
                item["ci_count"] = cur.fetchone()[0]
                if c.payload.get("lifecycle") in ("retiring", "retired"):
                    cur.execute("""SELECT count(*) FROM cmdb.ci_reconciliation_state s, jsonb_each(s.winners) w
                                    WHERE w.value->>'source' = %s""", (c.element,))
                    item["sole_winner_attributes"] = cur.fetchone()[0]
                    item["notes"].append(f"{item['sole_winner_attributes']} öznitelik değerini bu kaynak veriyor; "
                                         "emeklilikte başka kaynak vermiyorsa sahipsiz kalır (önce tatbikat/önizleme).")
        if c.op in RELATION_OPERATIONS:
            item.update(_relation_impact(ctx, cur, c))
        if c.op in ("add_choice", "modify_choice"):
            item.update(_choice_impact(ctx, cur, c))
        out.append(item)
    if any(c.op in POLICY_OPERATIONS for c in changes):
        # Politika değişikliği (Z1.3): yaklaşan değişikliklerin risk düzeyi ve onay durumu eski/yeni politikayla
        base = _effective_metadata(ctx, cur)
        dry = policy_dry_run(ctx, base, apply_changes(base, changes))
        out.append({"change": "Politika değişikliğinin etki provası", "notes": dry["notes"], "high": dry["high"],
                    "policy_dry_run": dry})
    if any(c.op in PROCESS_OPERATIONS for c in changes):
        # Süreç değişikliği (E1.4b): açık kayıtlara etki (geçişi kalkan, yeni zorunlu alanı boş, iş süresi değişen)
        from ..process_view import dry_run as process_dry_run
        base = _effective_metadata(ctx, cur)
        pdry = process_dry_run(cur, base, apply_changes(base, changes), changes)
        out.append({"change": "Süreç değişikliğinin etki provası", "notes": pdry["notes"], "high": pdry["high"],
                    "process_dry_run": pdry})
    if any(c.op in RULE_OPERATIONS for c in changes):
        # Kural değişikliği (K1.2): bugünkü kaynak kayıtları üzerinde eski/yeni kuralla kuru çalıştırma
        base = _effective_metadata(ctx, cur)
        dry = rule_dry_run(cur, base, apply_changes(base, changes), changes)
        if dry is not None:
            out.append({"change": "Kural değişikliğinin etki provası", "notes": dry["notes"], "high": dry["high"],
                        "dry_run": dry})
    return out


#: İlişki işleminde yüksek etki eşiği: bu kadar var olan ilişkinin izin durumu veya etki yönü değişirse onay gerekçe ister
RELATION_HIGH = 50
#: Seçim değerinde yüksek etki: kullanımdan kaldırılan ya da eşlenen değeri bu kadar CI taşıyorsa onay gerekçe ister
CHOICE_HIGH = 100


def _value_sql(md: Any, table: str, element: str) -> tuple[Any, list[str]]:
    """Seçim alanının CI'daki değeri (sütun ya da JSONB) ve alanı taşıyan sınıflar. Alan adı sözlükten gelir."""
    from psycopg import sql as psql

    from evren_core.metadata import CORE_COLUMNS

    fdef = md.fields_of(table).get(element) or {}
    classes = [n for n in md.class_map if table in md.hierarchy.ancestors(n)]
    if fdef.get("storage") == "column" and element in CORE_COLUMNS:
        return psql.SQL("c.{}").format(psql.Identifier(element)), classes
    return psql.SQL("c.class_attributes->>{}").format(psql.Literal(element)), classes


def _choice_impact(ctx: Ctx, cur: Any, c: Change) -> dict[str, Any]:
    """Seçim değeri işleminin etkisi (C1.8b, ADR-0090): değeri taşıyan CI, bağlı alt değerler, eşlenecek eski değerleri
    taşıyan CI, kayıtlı liste görünümleri. Yalnız sayı."""
    from psycopg import sql as psql

    from evren_core.normalize import ascii_fold

    md = ctx.state.metadata
    p = c.payload
    element = str(c.element or "")
    fdef = md.fields_of(c.table).get(element) if c.table in md.class_map else None
    if not fdef or not fdef.get("choice"):
        return {}
    table = fdef.get("_table", c.table)
    value = str(p.get("value"))
    expr, classes = _value_sql(md, table, element)
    out: dict[str, Any] = {"notes": [], "high": False}
    cur.execute(psql.SQL("SELECT count(*) FROM cmdb.cmdb_ci c WHERE c.sys_class_name = ANY(%s) AND {} = %s").format(expr),
                (classes, value))
    using = out["ci_count"] = cur.fetchone()[0]
    if c.op == "add_choice":
        out["notes"].append(f"{using} CI'da bu değer zaten var (kaynakta serbest metin olarak gelmiş); artık liste değeri."
                            if using else "Yeni değer: hiçbir CI'da yok; elle girişte ve kaynak eşlemesinde seçilebilir.")
        return out
    if "label_tr" in p or "label" in p:
        out["notes"].append("Etiket değişir; kod (ServiceNow'da saklanan değer) aynı kalır: kayıtlar, replika ve kurallar "
                            "etkilenmez.")
    if "sequence" in p:
        out["notes"].append("Yalnız listedeki sıra değişir.")
    if p.get("inactive") is True:
        out["notes"].append(f"{using} CI'da bu değer var; değer kayıtlarda kalır, yeni seçimde sunulmaz. Kaynak göndermeye "
                            "devam ederse yine yazılır.")
        kids = [ch for ch in md.choices if ch["table"] == table and ch.get("depends_on") == element]
        n = sum(1 for ch in kids for v in ch["values"] if str(v.get("dependent_value")) == value and not v.get("inactive"))
        if n:
            out["notes"].append(f"Bu değere bağlı {n} alt değer var; üst değer seçilemeyince onlar da seçilemez.")
        cur.execute("SELECT count(*) FROM ui.list_view WHERE definition::text LIKE %s",
                    (f"%{element}={value}%",))
        views = cur.fetchone()[0]
        if views:
            out["notes"].append(f"{views} kayıtlı liste görünümü bu değerle süzüyor; görünümler çalışmaya devam eder.")
        out["high"] = using >= CHOICE_HIGH
    elif p.get("inactive") is False:
        out["notes"].append("Değer yeniden seçilebilir olur.")
    if "aliases" in p:
        aliases = [a for a in (p.get("aliases") or []) if isinstance(a, str)]
        ch = md.choice_list(table, element) or {"values": []}
        before = next((v.get("aliases") or [] for v in ch["values"] if str(v["value"]) == value), [])
        added = [a for a in aliases if ascii_fold(a).strip().lower() not in {ascii_fold(b).strip().lower() for b in before}]
        if added:
            cur.execute(psql.SQL("SELECT count(*) FROM cmdb.cmdb_ci c WHERE c.sys_class_name = ANY(%s) "
                                 "AND lower(trim({})) = ANY(%s)").format(expr), (classes, [a.strip().lower() for a in added]))
            mapped = out["mapped_ci_count"] = cur.fetchone()[0]
            out["notes"].append(f"{mapped} CI'daki eski değer ({', '.join(added[:5])}) dağıtımdan sonra \"{value}\" olur; "
                                "uzlaştırıcı bu CI'ları yeniden uzlaştırır, kaynak aynı eski değeri gönderdikçe çevrilir.")
            out["high"] = out["high"] or mapped >= CHOICE_HIGH
        removed = [b for b in before if ascii_fold(b).strip().lower() not in {ascii_fold(a).strip().lower() for a in aliases}]
        if removed:
            out["notes"].append(f"Eşlemesi kalkan eski değerler ({', '.join(removed[:5])}) bundan sonra liste dışı kalır; "
                                "daha önce çevrilmiş CI'lar kaynak yeniden gönderince eski değere döner.")
    return out


#: Zorla kipine geçişte bu kadar izinsiz ilişki kalkacaksa yüksek etki (onaylayan gerekçe yazar)
ENFORCE_HIGH = 50


def _enforcement_impact(cur: Any, base: Any, mode: str) -> dict[str, Any]:
    """Uygulama kipi değişikliğinin etkisi (C2.4): bugünkü ilişkilerden kaçı kurallara göre izinsiz (sınıf çifti ve tip
    başına sayılır), kaynağın bildirdiği ve yalnız elle girilmiş olanlar. Yalnız sayı."""
    current = (base.relationship_rules or {}).get("enforcement", "warn")
    cur.execute("""SELECT pc.sys_class_name, t.name, cc.sys_class_name,
                          count(*) FILTER (WHERE EXISTS (SELECT 1 FROM cmdb.cmdb_rel_ci_source s
                                                          WHERE s.rel_sys_id = r.sys_id AND s.data_source <> 'Manual')),
                          count(*)
                     FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                     JOIN cmdb.cmdb_ci pc ON pc.sys_id = r.parent JOIN cmdb.cmdb_ci cc ON cc.sys_id = r.child
                    GROUP BY 1, 2, 3""")
    rules = base.relations
    sourced = total = 0
    for pcls, rtype, ccls, n_src, n in cur.fetchall():
        if not rules.check(pcls, rtype, ccls).allowed:
            sourced += n_src
            total += n
    notes = [f"Kip: {ENFORCEMENT_TR.get(current, current)} → {ENFORCEMENT_TR.get(mode, mode)}. {ENFORCEMENT_HELP.get(mode, '')}",
             f"Bugün kurallara göre izinsiz ilişki: {total} (kaynağın bildirdiği {sourced})."]
    high = False
    if mode == "enforce" and sourced:
        notes.append(f"Kaynağın bildirdiği {sourced} izinsiz ilişki yazılmaz olur ve bir sonraki tam ve sağlıklı çalışmada "
                     "kalkar (devre kesici OK iken). Önce eksik kural mı, yanlış ilişki mi ayırın: eksik kural "
                     "eklenmezse doğru bağımlılık da kaybolur.")
        high = sourced >= ENFORCE_HIGH
    if mode == "off" and total:
        notes.append("Açık \"izinli olmayan ilişki\" bulguları sonraki değerlendirmede kapanır; elle ilişki girişinde "
                     "kural denetimi yapılmaz.")
    notes.append("Dağıtımla yürürlüğe girer (değişiklik dosyası); tersi taslak olarak hazırlanabilir.")
    return {"relation_count": total, "notes": notes, "high": high}


def _relation_impact(ctx: Ctx, cur: Any, c: Change) -> dict[str, Any]:
    """İlişki işleminin etkisi (F1-22): bugünkü ``cmdb_rel_ci``'da kaç ilişkinin izin durumu veya etki yönü değişir.
    Sınıf çifti başına sayılır, kural motoru eski ve yeni kurallarla değerlendirilir (yalnızca sayı)."""
    base = _effective_metadata(ctx, cur)
    p = c.payload
    if c.op == "set_relation_enforcement":
        return _enforcement_impact(cur, base, str(p.get("enforcement")))
    rtype = str(p.get("type") or c.element or "")
    cur.execute("""SELECT pc.sys_class_name, cc.sys_class_name, count(*)
                     FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
                     JOIN cmdb.cmdb_ci pc ON pc.sys_id = r.parent JOIN cmdb.cmdb_ci cc ON cc.sys_id = r.child
                    WHERE t.name = %s GROUP BY 1, 2""", (rtype,))
    groups = cur.fetchall()
    total = sum(n for _p, _c, n in groups)
    if c.op == "add_relationship_type":
        return {"relation_count": 0, "notes": [
            "Yeni tip. İzinli ilişki kuralı eklenmeden kaynaktan gelen bu tipteki ilişki izinsiz sayılır.",
            "Tip adı ServiceNow'daki cmdb_rel_type adıyla birebir aynı olmalı; içe aktarma ve replika adla eşler."]}
    if c.op == "modify_relationship_type":
        old = base.impact_directions.get(rtype, "none")
        new = p.get("impact", old)
        notes = []
        high = False
        if new != old:
            notes.append(f"{total} ilişkinin etki yönü değişir. Etki analizi ve görev önceliği (taşıdığı hizmet) bu "
                         "ilişkilerde yeni yönde yürür; bir sunucunun hangi hizmeti taşıdığı değişebilir.")
            high = total >= RELATION_HIGH
        if "label_tr" in p:
            notes.append("Türkçe ad yalnızca ekranlarda görünür; ilişkiler değişmez.")
        return {"relation_count": total, "notes": notes, "high": high}
    try:
        after = apply_changes(base, [c])
    except ChangeError:
        return {"relation_count": total, "notes": []}
    old_rules = RelationRules.from_metadata(base.relationship_rules or {}, base.hierarchy)
    new_rules = RelationRules.from_metadata(after.relationship_rules or {}, after.hierarchy)
    gained = lost = 0
    for pcls, ccls, n in groups:
        was, now = old_rules.check(pcls, rtype, ccls).allowed, new_rules.check(pcls, rtype, ccls).allowed
        gained += n if now and not was else 0
        lost += n if was and not now else 0
    mode = (base.relationship_rules or {}).get("enforcement", "warn")
    notes = []
    if c.op == "add_relation_rule":
        covering = old_rules.check(str(p.get("parent")), rtype, str(p.get("child")))
        if covering.allowed and covering.rule is not None:
            r = covering.rule
            notes.append(f"Bu ilişki zaten daha genel bir kuralla izinli ({r.parent} --{r.type}--> {r.child}); yeni "
                         "kural yalnızca daha özel açıklama getirir.")
        notes.append(f"{gained} var olan ilişki izinli hâle gelir; açık \"izinli olmayan ilişki\" bulguları sonraki "
                     "değerlendirmede kapanır." if gained else
                     "Bugün bu sınıflar arasında izinsiz sayılan bu tipte ilişki yok; kural yeni gelen ilişkilere uygulanır.")
    else:
        key = f"{p.get('parent')} --{rtype}--> {p.get('child')}"
        if any(i.get("kind") == "relationship_rules" and str(i.get("key")) == key
               for i in (base.verification or {}).get("items") or []):
            notes.append("Bu kural ServiceNow belgesiyle doğrulama defterinde kayıtlı; kaldırılınca defter kaydı da düşer "
                         "(karar bu değişiklik setinde kayıtlı kalır).")
        notes.append(f"{lost} var olan ilişki izinsiz hâle gelir. İlişki silinmez; " + (
            "zorlama kipi 'uyar': \"izinli olmayan ilişki\" kalite kuralı etkinse bulgu açılır." if mode == "warn" else
            "zorlama kipi 'zorla': yeni gelen bu ilişki reddedilir, kaynak kaydı kuyruğa düşer." if mode == "enforce" else
            "zorlama kipi 'kapalı': denetlenmez.") if lost else
            "Bugün bu kurala dayanan ilişki yok.")
    return {"relation_count": total, "became_allowed": gained, "became_not_allowed": lost, "notes": notes,
            "high": lost >= RELATION_HIGH}


def _high_impact(row: dict[str, Any]) -> bool:
    return any(bool(i.get("high")) for i in (row.get("impact") or []))


def _caps(ctx: Ctx, row: dict[str, Any], family: str = "schema") -> dict[str, bool]:
    me = ctx.principal.audit_id
    can_draft = _can(ctx, family, "draft")
    can_approve = _can(ctx, family, "approve")
    mine = row["created_by"] == me
    return {"can_submit": can_draft and mine and row["state"] == "draft",
            "can_approve": can_approve and not mine and row["state"] == "in_review",
            "can_reject": can_approve and not mine and row["state"] in ("draft", "in_review", "approved"),
            "can_publish": can_approve and not mine and row["state"] == "approved"}


def _row(cur: Any, set_id: str) -> dict[str, Any]:
    cur.execute("""SELECT sys_id, name, description, state, created_by, created_on, submitted_on, approved_by,
                          approved_on, rejected_by, rejected_on, decision_note, published_by, published_on, validation,
                          impact, artifact_name, artifact_sha256, rollback, reverts
                     FROM meta.schema_change_set WHERE sys_id = %s""", (set_id,))
    r = cur.fetchone()
    if r is None:
        raise ApiError(404, "bulunamadi", "Değişiklik seti bulunamadı.")
    keys = ("id", "name", "description", "state", "created_by", "created_on", "submitted_on", "approved_by",
            "approved_on", "rejected_by", "rejected_on", "decision_note", "published_by", "published_on", "validation",
            "impact", "artifact_name", "artifact_sha256", "rollback", "reverts")
    return dict(zip(keys, r, strict=True))


def _deploy_status(cur: Any, names: list[str]) -> dict[str, dict[str, Any]]:
    """Yayımlanan setin dağıtımdan sonraki durumu (K1.5): uzlaştırıcı dosyayı ne zaman uyguladı ve onun açtığı yeniden
    uzlaştırma işi (dosyayı ilk kez içeren iş). İş yoksa kural sonucu değiştirmemiştir (ör. yalnız eskime)."""
    if not names:
        return {}
    cur.execute("SELECT name, first_seen_at FROM meta.applied_change_file WHERE name = ANY(%s)", (names,))
    seen = dict(cur.fetchall())
    cur.execute("""SELECT DISTINCT ON (f) f, r.status, r.done, r.total, r.changed, r.failed, r.finished_at
                     FROM meta.rule_rollout r CROSS JOIN LATERAL unnest(r.change_files) f
                    WHERE f = ANY(%s) ORDER BY f, r.created_at""", (names,))
    jobs = {f: {"status": st, "done": d, "total": t, "changed": ch, "failed": fl,
                "finished_at": fin.isoformat() if fin else None} for f, st, d, t, ch, fl, fin in cur.fetchall()}
    out: dict[str, dict[str, Any]] = {}
    for n in names:
        job = jobs.get(n)
        if n not in seen:
            label, state = "Yayımlandı; dağıtım bekleniyor", "pending"
        elif job is None:
            label, state = "Dağıtıldı; var olan CI'ların uzlaştırma sonucu değişmedi", "deployed"
        elif job["status"] == "running":
            label, state = f"Dağıtıldı; yeniden uzlaştırılıyor ({job['done']}/{job['total']} CI)", "running"
        else:
            label = f"Dağıtıldı; {job['done']} CI yeniden uzlaştırıldı, {job['changed']} CI'da değer değişti"
            state = "done"
        out[n] = {"state": state, "label": label, "deployed_at": seen[n].isoformat() if n in seen else None,
                  "rollout": job}
    return out


def _set_ref(r: Any) -> dict[str, Any] | None:
    return {"id": r[0], "name": r[1], "state": r[2], "state_label": STATE_TR[r[2]]} if r else None


def _reverted_by(cur: Any, set_id: str) -> dict[str, Any] | None:
    """Bu seti geri alan (reddedilmemiş) set (K1.4)."""
    cur.execute("""SELECT sys_id, name, state FROM meta.schema_change_set WHERE reverts = %s AND state <> 'rejected'
                    ORDER BY created_on DESC LIMIT 1""", (set_id,))
    return _set_ref(cur.fetchone())


def _set_by_id(cur: Any, set_id: str) -> dict[str, Any] | None:
    cur.execute("SELECT sys_id, name, state FROM meta.schema_change_set WHERE sys_id = %s", (set_id,))
    return _set_ref(cur.fetchone())


def _present(ctx: Ctx, cur: Any, row: dict[str, Any]) -> dict[str, Any]:
    changes = _changes_of(cur, row["id"])
    family = "policy" if changes and all(c.op in POLICY_OPERATIONS for c in changes) else "schema"
    rollback, reverts = row.pop("rollback"), row.pop("reverts")
    out = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in row.items()}
    reverted_by = _reverted_by(cur, row["id"])
    back = [Change(c["op"], c["table"], c.get("element"), c.get("payload") or {}) for c in rollback or []]
    revert = {"available": rollback is not None,
              "changes": [{"label": OP_TR.get(c.op, c.op), "description": describe(c)} for c in back],
              "reverted_by": reverted_by,
              "reverts": _set_by_id(cur, reverts) if reverts else None,
              "can": bool(rollback is not None and row["state"] == "published" and reverted_by is None
                          and _can(ctx, family, "draft"))}
    deploy = _deploy_status(cur, [row["artifact_name"]]).get(row["artifact_name"]) if row["artifact_name"] else None
    if family == "policy" and deploy and deploy["state"] == "pending":
        # Politika yayından beri yürürlükte (policy_state); dosya kalıcı kayıt için dağıtım bekliyor
        deploy = {**deploy, "state": "in_force", "label": "Yürürlükte (yayından beri); dosya dağıtım bekliyor"}
    return {**out, "state_label": STATE_TR[row["state"]], "family": family,
            "changes": [{**c.as_dict(), "label": OP_TR.get(c.op, c.op), "description": describe(c)} for c in changes],
            "revert": revert, "deploy": deploy, **_caps(ctx, row, family)}


def _event(ctx: Ctx, cur: Any, action: str, set_id: str, detail: dict[str, Any]) -> None:
    cur.execute("INSERT INTO audit.security_event (principal, action, resource, decision, detail) "
                "VALUES (%s, %s, %s, 'allow', %s)",
                (ctx.principal.audit_id, action, f"schema_change_set:{set_id}", Jsonb(detail)))


@router.get("/catalog")
def catalog(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Değişiklik seti formu için sözlük: sınıflar (kendi alanlarıyla), referans tabloları, roller, kaynaklar."""
    ctx.require("cmdb_ci", "read")
    md = ctx.state.metadata
    classes = []
    for c in md.classes:
        fields = [{"name": f["name"], "label_tr": f.get("label_tr", f["name"]), "type": f.get("type"),
                   "storage": f.get("storage", "jsonb"), "sensitivity": f.get("sensitivity", "internal"),
                   "choice": bool(f.get("choice")), "deprecated": bool(f.get("deprecated")),
                   "max_length": f.get("max_length")} for f in c.get("fields") or []]
        classes.append({"name": c["name"], "label_tr": c.get("label_tr", c["name"]), "parent": c.get("extends"),
                        "fields": fields})
    reg = md.sources
    return {
        "classes": sorted(classes, key=lambda c: ascii_fold(c["label_tr"])),
        "reference_tables": [{"name": t["name"], "label_tr": t.get("label_tr", t["name"])} for t in md.reference_tables],
        "roles": [{"name": r["name"], "label_tr": r["label_tr"]} for r in md.source_roles],
        "sources": [{"name": s.name, "label_tr": s.label_tr, "role": s.role, "lifecycle": s.lifecycle,
                     "lifecycle_label": LIFECYCLE_TR[s.lifecycle], "role_rank": s.role_rank,
                     "transitions": [{"value": t, "label": LIFECYCLE_TR[t]} for t in TRANSITIONS[s.lifecycle]]}
                    for s in sorted(reg.sources.values(), key=lambda s: (s.role, s.role_rank, s.name))],
        # Kural işlemleri Kural merkezi'nden (etki provasıyla), ilişki işlemleri Veri modeli → İlişki kuralları'ndan,
        # süreç işlemi Süreç tanımı'ndan hazırlanır; gelişmiş formda yer almaz (K1.2, F1-22, E1.4b)
        "operations": [{"op": op, "label": OP_TR[op]} for op in OPERATIONS
                       if op not in (*RULE_OPERATIONS, *RELATION_OPERATIONS, *POLICY_OPERATIONS, *PROCESS_OPERATIONS,
                                     "modify_choice")],  # seçim değeri Veri modeli → Değerler'den (C1.8b)
        "field_types": list(FIELD_TYPES), "sensitivities": list(SENSITIVITIES),
        "can_draft": ctx.grant("schema", "schema_draft").allowed,
        "can_approve": ctx.grant("schema", "schema_approve").allowed,
        "applied_change_files": sorted(ctx.state.applied_change_files),
    }


@router.get("/model")
def data_model(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Veri Modeli sayfası (U4.4): canlı metadata görünümü + okunabilir sınıflarda CI sayısı.

    Sözlük herkese açık bilgi değildir ama CMDB okuyucusunun görmesi gerekir; CI sayıları yalnızca kullanıcının
    okuyabildiği sınıflar için verilir (kısıtlı bir sınıfın varlığı sayı üzerinden sızmasın).
    """
    ctx.require("cmdb_ci", "read")
    md = ctx.state.metadata
    doc = model_view(md)
    readable = {c for c in md.hierarchy.parents if ctx.grant(c, "read").allowed}
    rows = ctx.conn.execute("SELECT sys_class_name, count(*) FROM cmdb.cmdb_ci "
                            "WHERE sys_class_name = ANY(%s) GROUP BY 1", (sorted(readable),)).fetchall()
    doc["ci_counts"] = {cls: int(n) for cls, n in rows}
    doc["can_draft"] = ctx.grant("schema", "schema_draft").allowed
    doc["applied_change_files"] = sorted(ctx.state.applied_change_files)
    return doc


@router.get("/change-sets")
def list_sets(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    with ctx.conn.cursor() as cur:
        cur.execute("""SELECT s.sys_id, s.name, s.state, s.created_by, s.created_on, s.approved_by, s.published_on,
                              (SELECT count(*) FROM meta.schema_change c WHERE c.change_set = s.sys_id), s.artifact_name,
                              s.rollback IS NOT NULL, s.reverts,
                              (SELECT r.sys_id FROM meta.schema_change_set r WHERE r.reverts = s.sys_id
                                 AND r.state <> 'rejected' LIMIT 1),
                              EXISTS (SELECT 1 FROM meta.schema_change c WHERE c.change_set = s.sys_id
                                         AND c.operation = ANY(%s))
                         FROM meta.schema_change_set s ORDER BY s.created_on DESC, s.sys_id LIMIT 200""",
                    (list(POLICY_OPERATIONS),))
        items = [{"id": i, "name": n, "state": st, "state_label": STATE_TR[st], "created_by": by,
                  "created_on": on.isoformat(), "approved_by": ab, "published_on": po.isoformat() if po else None,
                  "change_count": cnt, "artifact_name": an, "rule_set": rule_set, "reverts": rev, "reverted_by": rby,
                  "family": "policy" if pol else "schema"}
                 for i, n, st, by, on, ab, po, cnt, an, rule_set, rev, rby, pol in cur.fetchall()]
        deploy = _deploy_status(cur, [i["artifact_name"] for i in items if i["artifact_name"]])
        for i in items:
            i["deploy"] = deploy.get(i["artifact_name"]) if i["artifact_name"] else None
            if i["family"] == "policy" and i["deploy"] and i["deploy"]["state"] == "pending":
                i["deploy"] = {**i["deploy"], "state": "in_force",
                               "label": "Yürürlükte (yayından beri); dosya dağıtım bekliyor"}
    return {"items": items, "can_draft": ctx.grant("schema", "schema_draft").allowed,
            "can_approve": ctx.grant("schema", "schema_approve").allowed}


@router.get("/change-sets/{set_id}")
def get_set(set_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    ctx.require("cmdb_ci", "read")
    _valid_id(set_id)
    with ctx.conn.cursor() as cur:
        return _present(ctx, cur, _row(cur, set_id))


class ChangeSetCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: list[ChangeItem] = Field(min_length=1, max_length=50)


@router.post("/change-sets/validate", dependencies=[Depends(require_csrf)])
def validate_set(body: ChangeSetCheck, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Sihirbazın gözden geçirme adımı (U8.7, ADR-0038): kaydetmeden doğrulama ve etki. Hata 200 ile ``ok: false``."""
    _need_some_draft(ctx)
    try:
        changes = parse_changes([c.model_dump() for c in body.changes])
    except ChangeError as exc:
        return {"ok": False, "errors": exc.errors, "impact": [], "changes": []}
    _need(ctx, _family(changes), "draft")
    with ctx.conn.cursor() as cur:
        _result, validation = _validate(ctx, cur, changes)
        impact = _impact(ctx, cur, changes) if validation["ok"] else []
    return {"ok": validation["ok"], "errors": validation["errors"], "impact": impact,
            "changes": [describe(c) for c in changes]}


class RulePreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: list[ChangeItem] = Field(min_length=1, max_length=20)


@router.post("/rule-preview", dependencies=[Depends(require_csrf)])
def rule_preview(body: RulePreview, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Kural değişikliğinin etki provası (K1.2, ADR-0047): taslak oluşturmadan doğrulama ve kuru çalıştırma. Yazmaz;
    yanıtta değer yok, yalnızca alan, kaynak ve sayı. Yalnızca kural işlemleri kabul edilir."""
    ctx.require("schema", "schema_draft")
    try:
        changes = parse_changes([c.model_dump() for c in body.changes])
    except ChangeError as exc:
        raise ApiError(422, "gecersiz_degisiklik", "Değişiklik doğrulanamadı.", [{"hata": e} for e in exc.errors]) from None
    if any(c.op not in RULE_OPERATIONS for c in changes):
        raise ApiError(422, "gecersiz_degisiklik", "Önizleme yalnızca kural işlemleri içindir.")
    with ctx.conn.cursor() as cur:
        result, validation = _validate(ctx, cur, changes)
        if not validation["ok"]:
            return {"ok": False, "errors": validation["errors"], "changes": [describe(c) for c in changes]}
        base = _effective_metadata(ctx, cur)
        dry = rule_dry_run(cur, base, result, changes)
    return {"ok": True, "errors": [], "changes": [describe(c) for c in changes], "dry_run": dry}


@router.post("/policy-preview", dependencies=[Depends(require_csrf)])
def policy_preview(body: RulePreview, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Politika değişikliğinin etki provası (Z1.3, ADR-0067): doğrulama ve yaklaşan değişikliklerin eski/yeni risk
    düzeyi ile onay durumu. Yazmaz; yalnız sayı ve görülebilen değişiklik numarası."""
    ctx.require("policy", "policy_draft")
    try:
        changes = parse_changes([c.model_dump() for c in body.changes])
    except ChangeError as exc:
        raise ApiError(422, "gecersiz_degisiklik", "Değişiklik doğrulanamadı.", [{"hata": e} for e in exc.errors]) from None
    if _family(changes) != "policy":
        raise ApiError(422, "gecersiz_degisiklik", "Önizleme yalnızca politika işlemleri içindir.")
    with ctx.conn.cursor() as cur:
        result, validation = _validate(ctx, cur, changes)
        if not validation["ok"]:
            return {"ok": False, "errors": validation["errors"], "changes": [describe(c) for c in changes]}
        dry = policy_dry_run(ctx, _effective_metadata(ctx, cur), result)
    return {"ok": True, "errors": [], "changes": [describe(c) for c in changes], "dry_run": dry}


@router.post("/process-preview", dependencies=[Depends(require_csrf)])
def process_preview(body: RulePreview, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Süreç değişikliğinin etki provası (E1.4b, ADR-0081): doğrulama (mahsur durum, formda olmayan zorunlu alan, onay
    akışı) ve açık kayıtlara etki. Yazmaz; yalnız sayı ve görülebilen kayıt numarası (Süreç uzmanı ve şema rolleri)."""
    ctx.require("schema", "schema_draft")
    try:
        changes = parse_changes([c.model_dump() for c in body.changes])
    except ChangeError as exc:
        raise ApiError(422, "gecersiz_degisiklik", "Değişiklik doğrulanamadı.", [{"hata": e} for e in exc.errors]) from None
    if any(c.op not in PROCESS_OPERATIONS for c in changes):
        raise ApiError(422, "gecersiz_degisiklik", "Önizleme yalnızca süreç işlemleri içindir.")
    from ..process_view import dry_run as process_dry_run
    with ctx.conn.cursor() as cur:
        result, validation = _validate(ctx, cur, changes)
        if not validation["ok"]:
            return {"ok": False, "errors": validation["errors"], "changes": [describe(c) for c in changes]}
        dry = process_dry_run(cur, _effective_metadata(ctx, cur), result, changes)
    return {"ok": True, "errors": [], "changes": [describe(c) for c in changes], "dry_run": dry}


@router.post("/change-sets", dependencies=[Depends(require_csrf)], status_code=201)
def create_set(body: ChangeSetCreate, ctx: Ctx = Depends(context)) -> JSONResponse:
    _need_some_draft(ctx)
    p = ctx.principal
    try:
        changes = parse_changes([c.model_dump() for c in body.changes])
    except ChangeError as exc:
        raise ApiError(422, "gecersiz_degisiklik", "Değişiklik seti doğrulanamadı.", [{"hata": e} for e in exc.errors]) from None
    family = _family(changes)
    _need(ctx, family, "draft")
    digest = request_hash("change-set", body.model_dump(exclude={"idempotency_key"}))
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, p.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        _result, validation = _validate(ctx, cur, changes)
        if not validation["ok"]:
            raise ApiError(422, "gecersiz_degisiklik", "Değişiklik seti doğrulanamadı.",
                           [{"hata": e} for e in validation["errors"]])
        cur.execute("""INSERT INTO meta.schema_change_set (name, description, created_by, validation)
                       VALUES (%s, %s, %s, %s) RETURNING sys_id""",
                    (body.name.strip(), body.description, p.audit_id, Jsonb(validation)))
        set_id = cur.fetchone()[0]  # type: ignore[index]
        for seq, c in enumerate(changes, 1):
            cur.execute("""INSERT INTO meta.schema_change (change_set, sequence, operation, target_table, target_element,
                                                          payload) VALUES (%s, %s, %s, %s, %s, %s)""",
                        (set_id, seq, c.op, c.table, c.element, Jsonb(dict(c.payload))))
        _event(ctx, cur, "schema_draft", set_id, {"changes": len(changes)})
        response = {"id": set_id, "state": "draft", "state_label": STATE_TR["draft"], "replayed": False,
                    "family": family, "message": "Taslak kaydedildi. Onaya göndermek için 'Onaya gönder'."}
        remember(cur, p.audit_id, body.idempotency_key, "/api/v1/schema/change-sets", digest, 201, response)
    return JSONResponse(response, status_code=201)


def _transition(ctx: Ctx, set_id: str, action: str, body: Decision | None = None) -> dict[str, Any]:
    _valid_id(set_id)
    me = ctx.principal.audit_id
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        cur.execute("SELECT 1 FROM meta.schema_change_set WHERE sys_id = %s FOR UPDATE", (set_id,))
        row = _row(cur, set_id)
        changes = _changes_of(cur, set_id)
        if action in ("approve", "reject", "publish") and row["created_by"] == me:
            raise ApiError(403, "hazirlayan_onaylayamaz", "Değişiklik setini hazırlayan kişi onaylayamaz, reddedemez veya "
                                                           "yayınlayamaz (görevler ayrılığı).")
        if action == "submit":
            if row["created_by"] != me:
                raise ApiError(403, "yalniz_hazirlayan", "Seti yalnızca hazırlayan onaya gönderebilir.")
            if row["state"] != "draft":
                raise ApiError(409, "durum_uygun_degil", "Yalnızca taslak onaya gönderilebilir.", [{"durum": row["state"]}])
            _r, validation = _validate(ctx, cur, changes)
            if not validation["ok"]:
                raise ApiError(422, "gecersiz_degisiklik", "Değişiklik seti güncel metadata ile doğrulanamadı.",
                               [{"hata": e} for e in validation["errors"]])
            cur.execute("""UPDATE meta.schema_change_set SET state = 'in_review', submitted_on = now(), validation = %s,
                                  impact = %s WHERE sys_id = %s""",
                        (Jsonb(validation), Jsonb(_impact(ctx, cur, changes)), set_id))
        elif action == "approve":
            if row["state"] != "in_review":
                raise ApiError(409, "durum_uygun_degil", "Yalnızca onay bekleyen set onaylanabilir.", [{"durum": row["state"]}])
            if _high_impact(row) and not (body and body.note and len(body.note.strip()) >= 10):
                raise ApiError(422, "gerekce_gerekli", "Etki provası yüksek etki gösteriyor: onay için en az 10 karakterlik "
                                                       "gerekçe yazın (toplu değişiklik freni).")
            _r, validation = _validate(ctx, cur, changes)
            if not validation["ok"]:
                raise ApiError(422, "gecersiz_degisiklik", "Değişiklik seti güncel metadata ile artık uyumsuz; reddedin.",
                               [{"hata": e} for e in validation["errors"]])
            cur.execute("""UPDATE meta.schema_change_set SET state = 'approved', approved_by = %s, approved_on = now(),
                                  decision_note = %s, validation = %s WHERE sys_id = %s""",
                        (me, body.note if body else None, Jsonb(validation), set_id))
        elif action == "reject":
            if row["state"] not in ("draft", "in_review", "approved"):
                raise ApiError(409, "durum_uygun_degil", "Bu set reddedilemez.", [{"durum": row["state"]}])
            cur.execute("""UPDATE meta.schema_change_set SET state = 'rejected', rejected_by = %s, rejected_on = now(),
                                  decision_note = %s WHERE sys_id = %s""", (me, body.note if body else None, set_id))
        elif action == "publish":
            if row["state"] != "approved":
                raise ApiError(409, "durum_uygun_degil", "Yalnızca onaylanmış set yayınlanabilir.", [{"durum": row["state"]}])
            _r, validation = _validate(ctx, cur, changes, exclude=set_id)
            if not validation["ok"]:
                raise ApiError(422, "gecersiz_degisiklik", "Değişiklik seti güncel metadata ile artık uyumsuz; reddedin.",
                               [{"hata": e} for e in validation["errors"]])
            # Önceki sürüme dönüş (K1.4): tersi, setin uygulandığı metadata'ya göre (yalnız kural setleri)
            back = inverse_changes(_effective_metadata(ctx, cur, exclude=set_id), changes)
            now = datetime.now(UTC)
            slug = re.sub(r"[^a-z0-9]+", "-", ascii_fold(row["name"]).lower()).strip("-")[:40] or "degisiklik"
            name = f"{now:%Y%m%d%H%M}-{set_id[:8]}-{slug}.yaml"
            text = render_change_file({"id": set_id, "name": row["name"], "description": row["description"],
                                       "prepared_by": row["created_by"], "approved_by": row["approved_by"],
                                       "approved_on": row["approved_on"].isoformat() if row["approved_on"] else None,
                                       "published_on": now.isoformat()}, changes)
            sha = hashlib.sha256(text.encode()).hexdigest()
            cur.execute("""UPDATE meta.schema_change_set SET state = 'published', published_by = %s, published_on = %s,
                                  artifact_name = %s, artifact = %s, artifact_sha256 = %s, rollback = %s
                            WHERE sys_id = %s""",
                        (me, now, name, text, sha, Jsonb([c.as_dict() for c in back]) if back else None, set_id))
            if any(c.op in POLICY_OPERATIONS and c.table == "retention" for c in changes):
                # Saklama süreleri veritabanı işlevlerince uygulanır (Z1.3b): işlev değeri onaylı setten okur
                cur.execute("SELECT meta.apply_published_retention(%s)",
                            (sorted(ctx.state.metadata.applied_changes),))
        _event(ctx, cur, f"schema_{action}", set_id, {"note": bool(body and body.note)})
        result = _present(ctx, cur, _row(cur, set_id))
    messages = {"submit": "Onaya gönderildi.", "approve": "Onaylandı. Yayınlamak için 'Yayınla'.",
                "reject": "Reddedildi.",
                "publish": "Yayınlandı. Değişiklik dosyasını metadata/changes/ altına PR ile ekleyin; dağıtımda "
                           "load_metadata uygular."}
    if action == "publish" and result.get("family") == "policy":
        return {**result, "message": "Yayınlandı ve hemen yürürlükte. Kalıcı kayıt için değişiklik dosyasını "
                                     "metadata/changes/ altına PR ile ekleyin."}
    return {**result, "message": messages[action]}


@router.post("/change-sets/{set_id}/submit", dependencies=[Depends(require_csrf)])
def submit_set(set_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _need(ctx, _set_family(ctx, set_id), "draft")
    return _transition(ctx, set_id, "submit")


@router.post("/change-sets/{set_id}/approve", dependencies=[Depends(require_csrf)])
def approve_set(set_id: str, body: Decision, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _need(ctx, _set_family(ctx, set_id), "approve")
    return _transition(ctx, set_id, "approve", body)


@router.post("/change-sets/{set_id}/reject", dependencies=[Depends(require_csrf)])
def reject_set(set_id: str, body: Decision, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _need(ctx, _set_family(ctx, set_id), "approve")
    return _transition(ctx, set_id, "reject", body)


@router.post("/change-sets/{set_id}/publish", dependencies=[Depends(require_csrf)])
def publish_set(set_id: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    _need(ctx, _set_family(ctx, set_id), "approve")
    return _transition(ctx, set_id, "publish")


class RevertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")


@router.post("/change-sets/{set_id}/revert", dependencies=[Depends(require_csrf)], status_code=201)
def revert_set(set_id: str, body: RevertRequest, ctx: Ctx = Depends(context)) -> JSONResponse:
    """Önceki sürüme dönüş (K1.4): yayımlanmış kural setinin ters işlemlerinden geri alma taslağı açar. Taslak her
    set gibi onaya gönderilir: etki provası, dört göz ve yayın yine geçerlidir; bu uç nokta kuralı değiştirmez."""
    _need(ctx, _set_family(ctx, set_id), "draft")
    p = ctx.principal
    digest = request_hash("change-set-revert", set_id)
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        if (prior := replay(cur, p.audit_id, body.idempotency_key, digest)) is not None:
            return prior
        cur.execute("SELECT 1 FROM meta.schema_change_set WHERE sys_id = %s FOR UPDATE", (set_id,))
        row = _row(cur, set_id)
        if row["state"] != "published":
            raise ApiError(409, "durum_uygun_degil", "Yalnızca yayımlanmış set geri alınabilir.", [{"durum": row["state"]}])
        if row["rollback"] is None:
            raise ApiError(409, "geri_alinamaz", "Bu set yalnız kural işlemlerinden oluşmuyor. Sınıf ve alan değişiklikleri "
                                                 "değişiklik dosyasının Git'te geri alınmasıyla geri alınır (ADR-0015).")
        if (open_ := _reverted_by(cur, set_id)) is not None:
            raise ApiError(409, "zaten_geri_aliniyor", f"Bu set için geri alma seti zaten var: {open_['name']} "
                                                       f"({open_['state_label']}).", [open_])
        back = [Change(c["op"], c["table"], c.get("element"), c.get("payload") or {}) for c in row["rollback"]]
        mine = {rule_target(c) for c in back}
        # Sonra yayımlanan ve aynı kurala dokunan set varsa önce o geri alınır (en yeniden eskiye). Birbirini geri
        # alan sonraki setler (A ve A'nın geri alması) yok sayılır: net etkileri yoktur.
        cur.execute("""SELECT sys_id, name, reverts FROM meta.schema_change_set
                        WHERE state = 'published' AND published_on > %s AND sys_id <> %s""",
                    (row["published_on"], set_id))
        later = {sid: (name, rev) for sid, name, rev in cur.fetchall()}
        cancelled = {rev for _n, rev in later.values() if rev in later} | \
                    {sid for sid, (_n, rev) in later.items() if rev in later}
        for sid, (name, _rev) in later.items():
            if sid in cancelled:
                continue
            if mine & {rule_target(c) for c in _changes_of(cur, sid)}:
                raise ApiError(409, "sonraki_degisiklik", f"Bu kurala daha sonra yayımlanan \"{name}\" seti de dokundu. "
                                                          "Önce onu geri alın (en yeniden eskiye).",
                               [{"id": sid, "name": name}])
        _result, validation = _validate(ctx, cur, back)
        if not validation["ok"]:
            raise ApiError(422, "gecersiz_degisiklik", "Geri alma güncel metadata ile doğrulanamadı.",
                           [{"hata": e} for e in validation["errors"]])
        published = row["published_on"].astimezone(UTC).strftime("%d.%m.%Y")
        cur.execute("""INSERT INTO meta.schema_change_set (name, description, created_by, validation, reverts)
                       VALUES (%s, %s, %s, %s, %s) RETURNING sys_id""",
                    (f"Geri al: {row['name']}"[:120],
                     f"\"{row['name']}\" setini ({published} yayını) önceki sürüme döndürür. Taslak yine etki provası ve "
                     "dört gözle onaylanır.", p.audit_id, Jsonb(validation), set_id))
        new_id = cur.fetchone()[0]  # type: ignore[index]
        for seq, c in enumerate(back, 1):
            cur.execute("""INSERT INTO meta.schema_change (change_set, sequence, operation, target_table, target_element,
                                                          payload) VALUES (%s, %s, %s, %s, %s, %s)""",
                        (new_id, seq, c.op, c.table, c.element, Jsonb(dict(c.payload))))
        _event(ctx, cur, "schema_draft", new_id, {"changes": len(back), "reverts": set_id})
        response = {"id": new_id, "state": "draft", "state_label": STATE_TR["draft"], "reverts": set_id,
                    "replayed": False,
                    "message": "Geri alma taslağı hazır. Onaya gönderin; etki provası ve dört göz yine geçerli."}
        remember(cur, p.audit_id, body.idempotency_key, f"/api/v1/schema/change-sets/{set_id}/revert", digest, 201,
                 response)
    return JSONResponse(response, status_code=201)


@router.get("/change-sets/{set_id}/artifact")
def artifact(set_id: str, ctx: Ctx = Depends(context)) -> Response:
    ctx.require("cmdb_ci", "read")
    _valid_id(set_id)
    row = ctx.conn.execute("SELECT artifact_name, artifact, artifact_sha256 FROM meta.schema_change_set "
                           "WHERE sys_id = %s AND state = 'published'", (set_id,)).fetchone()
    if row is None:
        raise ApiError(404, "bulunamadi", "Yayınlanmış değişiklik seti bulunamadı.")
    name, text, sha = row
    return Response(text.encode(), media_type="application/yaml", headers={
        "Content-Disposition": f'attachment; filename="{name}"', "X-Evren-Content-SHA256": sha})
