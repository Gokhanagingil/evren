"""Metadata değişiklik setleri (F1-11, ADR-0015) — ServiceNow "update set"in Git ile denetlenebilir karşılığı.

Bir değişiklik seti sıralı işlemlerden oluşur. Arayüzde hazırlanır, doğrulanır ve etki analizi yapılır; hazırlayan
dışında biri onaylar (veritabanı kısıtı); yayında ``metadata/changes/`` altına konacak bir değişiklik dosyası
üretilir. ``load_metadata`` temel YAML dosyalarını yükledikten sonra bu dosyaları ad sırasıyla uygular; böylece
temel dosyaların yorumları bozulmaz, her ortam aynı sonucu üretir ve geri alma ``git revert``'tür.

İşlemler (CLAUDE.md kural 6: sınıf alanı için DDL yazılmaz; yeni alanlar JSONB'de):

* ``add_class``            yeni sınıf (``u_`` önekli; ServiceNow özel tablo kuralı)
* ``add_field``            yeni alan (``u_`` önekli, JSONB)
* ``modify_field``         etiket, hassasiyet, uzunluk (yalnız artırma); Evren'in serbest metin alanını (``u_``, JSONB)
                           seçim listesine çevirme (``choice: true``; M1.5, F1-48): var olan yazımlar silinmez, liste
                           dışı değer olarak görünür ve aynı sette ya da sonra eşlenir (``modify_choice`` ``aliases``)
* ``deprecate_field``      kullanımdan kaldır (alan kalır, düzenlemeden gizlenir)
* ``add_choice``           seçim listesine değer (bağımlı listede üst değeriyle; isteğe bağlı sıra)
* ``modify_choice``        seçim değerinin Türkçe etiketi, sırası, kullanımdan kaldırılması/geri alınması ve eşlenen
                           eski değerleri (C1.8b, ADR-0090); kod ve üst değer değişmez (anlamı değiştirilemez)
* ``add_data_source``      aynı rolde yeni ürün — her zaman ``shadow`` başlar (ADR-0009)
* ``set_source_lifecycle`` yaşam döngüsü ve rol sırası (izinli geçişlerle)

Kural işlemleri (K1.2, ADR-0047; ``metadata/reconciliation_rules.yaml``):

* ``set_reconciliation_rule`` uzlaştırma kuralı: aynı sınıf ve aynı alan kümesi varsa öncelikleri değişir, yoksa yeni
  kural eklenir; kural 5 (yönetişim alanları) ve kural 8 (ürün adı yok) doğrulanır; ``remove: true`` kaldırır
* ``set_refresh_rule``        veri tazeleme süresi (sınıf × rol); ``remove: true`` kaldırır
* ``set_staleness_rule``      eskime eşikleri (sınıf); ``remove: true`` kaldırır
* ``set_identification_rule`` tanımlama (IRE) kuralının girdileri (``metadata/identification_rules.yaml``); yeni
  sınıf için açıklama zorunlu; ``remove: true`` sınıfın kendi kuralını kaldırır (üst sınıfın kuralı geçerli olur).
  Bağımlı kuralda (ADR-0029) yalnız girdiler değişir: üst bağlam (ilişki ya da başvuru alanı) ve kapsam sabittir,
  öznitelikler sınıfın alanı olmalıdır, kural kaldırılamaz; uzlaştırıcı dağıtımdan sonra var olan bağımlı CI'ların
  yerel anahtarlarını yeni girdilerle yeniden yazar (C1.8, ADR-0089)

Süreç işlemi (E1.4b, ADR-0081; ``metadata/task_model.yaml``, kural 6):

* ``set_process``             süreç kaydı sınıfının formu, durum geçişleri ya da durum kuralları (duruma girerken
  zorunlu alanlar, iş süresi etkisi); ``remove: true`` üst sınıfın tanımına döner. Şema setidir: dağıtımla yürürlüğe
  girer; açık kayıtlara etki provası API'dedir.

Önceki sürüme dönüş (K1.4): ``inverse_changes`` yalnız kural işlemlerinden oluşan setin tersini, setin uygulandığı
metadata'ya göre hesaplar; yayında saklanır ve panelden "geri alma taslağı" olarak yeniden değişiklik setine döner
(yine prova ve dört göz). ``rule_target`` iki işlemin aynı kurala dokunup dokunmadığını söyler.

Saf modüldür: dosya veya veritabanı erişimi yalnızca ``load_change_files``'tadır.
"""
from __future__ import annotations

import copy
import dataclasses
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .normalize import ascii_fold

__all__ = ["OPERATIONS", "POLICY_OPERATIONS", "PRIORITY_RANGE", "PROCESS_OPERATIONS", "RELATION_OPERATIONS", "RULE_OPERATIONS",
           "TRANSITIONS", "Change",
           "ChangeError", "apply_changes", "describe", "inverse_changes", "load_change_files", "parse_changes",
           "render_change_file", "rule_target"]

OPERATIONS = ("add_class", "add_field", "modify_field", "deprecate_field", "add_choice", "modify_choice", "add_data_source",
              "set_source_lifecycle", "set_reconciliation_rule", "set_refresh_rule", "set_staleness_rule",
              "set_identification_rule", "add_relationship_type", "modify_relationship_type", "add_relation_rule",
              "remove_relation_rule", "set_relation_enforcement", "set_policy", "set_process")
#: Politika işlemi (Z1.3, ADR-0067): kurum politikasının bir bölümü (dondurma takvimi, onay kuralları, eşikler)
POLICY_OPERATIONS = ("set_policy",)
#: Süreç işlemi (E1.4b, ADR-0081): süreç kaydı sınıfının formu, geçişleri ve durum kuralları (şema; dağıtımla yürürlükte)
PROCESS_OPERATIONS = ("set_process",)
#: Kural işlemleri: değişiklik seti ekranında ve Kural merkezi'nde etki provası bunlar için yapılır.
RULE_OPERATIONS = ("set_reconciliation_rule", "set_refresh_rule", "set_staleness_rule", "set_identification_rule")
#: İlişki modeli işlemleri (F1-22): Veri modeli → İlişki kuralları'ndan hazırlanır; etki, ilişki sayımıyla.
RELATION_OPERATIONS = ("add_relationship_type", "modify_relationship_type", "add_relation_rule", "remove_relation_rule",
                       "set_relation_enforcement")
#: Geri alınabilen işlemler (K1.4): tip eklemenin tersi yok (tip ServiceNow anahtarıdır, ilişkiler ona bağlanır).
#: Seçim değerinin değiştirilmesi de geri alınır (C1.8b): etiket, sıra, kullanım ve eşleme önceki hâline döner.
_INVERTIBLE = (*RULE_OPERATIONS, "modify_relationship_type", "add_relation_rule", "remove_relation_rule",
               "set_relation_enforcement",
               *POLICY_OPERATIONS, *PROCESS_OPERATIONS, "modify_choice")
#: Uzlaştırma önceliği aralığı (küçük kazanır) ve kural açıklaması üst sınırı.
PRIORITY_RANGE = (1, 999)
FIELD_TYPES = ("string", "integer", "decimal", "boolean", "reference", "glide_date", "glide_date_time")
SENSITIVITIES = ("public", "internal", "confidential", "restricted")
#: İzinli yaşam döngüsü geçişleri (ADR-0009). Etkin kaynak doğrudan emekli olmaz: önce devredilir.
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "shadow": ("active", "retired"), "active": ("retiring",), "retiring": ("active", "retired"), "retired": ()}
LIFECYCLE_TR = {"active": "etkin", "shadow": "gölge", "retiring": "devrediliyor", "retired": "emekli"}
OP_TR = {"add_class": "Sınıf ekle", "add_field": "Alan ekle", "modify_field": "Alanı değiştir",
         "deprecate_field": "Alanı kullanımdan kaldır", "add_choice": "Seçim değeri ekle",
         "modify_choice": "Seçim değerini değiştir",
         "add_data_source": "Veri kaynağı ekle (gölge)", "set_source_lifecycle": "Yaşam döngüsünü değiştir",
         "set_reconciliation_rule": "Uzlaştırma kuralı", "set_refresh_rule": "Veri tazeleme kuralı",
         "set_staleness_rule": "Eskime kuralı", "set_identification_rule": "Tanımlama kuralı",
         "add_relationship_type": "İlişki tipi ekle", "modify_relationship_type": "İlişki tipini değiştir",
         "add_relation_rule": "İzinli ilişki kuralı ekle", "remove_relation_rule": "İzinli ilişki kuralını kaldır",
         "set_relation_enforcement": "İlişki kurallarının uygulama kipi",
         "set_policy": "Politika değişikliği", "set_process": "Süreç tanımı"}
IMPACT_TR = {"parent": "ebeveyn çocuğa bağımlı", "child": "çocuk ebeveyne bağımlı", "none": "bağımlılık yok"}
_CUSTOM = re.compile(r"^u_[a-z][a-z0-9_]{0,60}$")
_SOURCE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{1,63}$")
#: ServiceNow ilişki tipi adı: "ebeveyn tanımlayıcı::çocuk tanımlayıcı" (harf, rakam, boşluk, tire; her yan 2–40)
_REL_SIDE = r"[A-Za-z0-9ÇĞİÖŞÜçğıöşü][A-Za-z0-9ÇĞİÖŞÜçğıöşü '\-]{0,38}[A-Za-z0-9ÇĞİÖŞÜçğıöşü]"
_REL_NAME = re.compile(rf"^{_REL_SIDE}::{_REL_SIDE}$")


class ChangeError(ValueError):
    """Uygulanamayan değişiklik. ``errors``: Türkçe, kullanıcıya gösterilebilir iletiler (girdi yansıtmaz)."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class Change:
    op: str
    table: str
    element: str | None
    payload: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"op": self.op, "table": self.table}
        if self.element is not None:
            out["element"] = self.element
        out["payload"] = dict(self.payload)
        return out


def parse_changes(items: Iterable[Mapping[str, Any]]) -> list[Change]:
    changes, errors = [], []
    for i, raw in enumerate(items, 1):
        op = raw.get("op")
        if op not in OPERATIONS:
            errors.append(f"{i}. işlem: tanımsız işlem türü")
            continue
        table = raw.get("table")
        element = raw.get("element")
        payload = raw.get("payload") or {}
        if not isinstance(table, str) or not table or (element is not None and not isinstance(element, str)) \
                or not isinstance(payload, Mapping):
            errors.append(f"{i}. işlem: tablo, öğe veya içerik biçimi geçersiz")
            continue
        changes.append(Change(op, table, element, dict(payload)))
    if not changes and not errors:
        errors.append("Değişiklik seti en az bir işlem içermeli")
    if errors:
        raise ChangeError(errors)
    return changes


def describe(c: Change) -> str:
    """İşlemin Türkçe tek cümlelik açıklaması (arayüz, değişiklik dosyası yorumu, denetim)."""
    p = c.payload
    if c.op == "add_class":
        return f"{c.table} sınıfı eklenir (üst sınıf {p.get('parent')}, etiket \"{p.get('label_tr')}\")"
    if c.op == "add_field":
        return f"{c.table}.{c.element} alanı eklenir ({p.get('type')}, \"{p.get('label_tr')}\", {p.get('sensitivity', 'internal')})"
    if c.op == "modify_field":
        parts = ["serbest metinden seçim listesine çevrilir (var olan yazımlar kalır, liste dışı görünür)"
                 if k == "choice" else f"{k} → {v}" for k, v in p.items()]
        return f"{c.table}.{c.element} alanı değişir: " + ", ".join(parts)
    if c.op == "deprecate_field":
        return f"{c.table}.{c.element} alanı kullanımdan kaldırılır (değerler kalır, düzenlenemez)"
    if c.op == "add_choice":
        under = f", üst değer \"{p['dependent_value']}\"" if p.get("dependent_value") is not None else ""
        return f"{c.table}.{c.element} seçim listesine \"{p.get('value')}\" ({p.get('label_tr')}{under}) eklenir"
    if c.op == "modify_choice":
        parts = []
        if "label_tr" in p:
            parts.append(f"Türkçe etiket → \"{p['label_tr']}\"")
        if "label" in p:
            parts.append(f"etiket → \"{p['label']}\"")
        if "sequence" in p:
            parts.append(f"sıra → {p['sequence']}")
        if p.get("inactive") is True:
            parts.append("kullanımdan kaldırılır (değer kayıtlarda kalır, yeni seçimde sunulmaz)")
        elif p.get("inactive") is False:
            parts.append("yeniden kullanıma açılır")
        if "aliases" in p:
            al = p.get("aliases") or []
            parts.append("eşlenen eski değerler: " + (", ".join(f"\"{a}\"" for a in al[:5])
                                                    + (f" ve {len(al) - 5} değer daha" if len(al) > 5 else "")
                                                    if al else "yok"))
        return f"{c.table}.{c.element} = \"{p.get('value')}\": " + "; ".join(parts)
    if c.op == "add_data_source":
        return f"{c.element} veri kaynağı {p.get('role')} rolünde gölge modda eklenir"
    if c.op == "set_source_lifecycle":
        rank = f", rol sırası {p['role_rank']}" if p.get("role_rank") is not None else ""
        return f"{c.element} veri kaynağı {LIFECYCLE_TR.get(str(p.get('lifecycle')), p.get('lifecycle'))} olur{rank}"
    if c.op == "set_reconciliation_rule":
        if p.get("remove"):
            return f"{c.table} uzlaştırma kuralı ({', '.join(p.get('attributes') or [])}) kaldırılır"
        order = sorted((p.get("priorities") or {}).items(), key=lambda kv: kv[1])
        prio = ", ".join(f"{r} {v}" for r, v in order) or "—"
        return f"{c.table} uzlaştırma kuralı ({', '.join(p.get('attributes') or [])}): öncelik {prio}"
    if c.op == "set_refresh_rule":
        if p.get("remove"):
            return f"{c.table} için {c.element} veri tazeleme kuralı kaldırılır"
        return f"{c.table} için {c.element} verisi {p.get('effective_days')} günden eskiyse sıradaki kaynak kabul edilir"
    if c.op == "set_identification_rule":
        if p.get("remove"):
            return f"{c.table} tanımlama kuralı kaldırılır (üst sınıfın kuralı geçerli olur)"
        entries = sorted(p.get("entries") or [], key=lambda e: e.get("priority", 0) if isinstance(e, Mapping) else 0)
        text = "; ".join(f"{e.get('priority')}: {'+'.join(e.get('attributes') or [])}" for e in entries
                         if isinstance(e, Mapping))
        return f"{c.table} tanımlama kuralı girdileri: {text or '—'}"
    if c.op == "set_staleness_rule":
        if p.get("remove"):
            return f"{c.table} eskime kuralı kaldırılır"
        return (f"{c.table}: {p.get('stale_after_days')} gün görülmezse eskimiş, {p.get('absent_candidate_after_days')} "
                "gün görülmezse emekliye ayırma adayı")
    if c.op == "add_relationship_type":
        return (f"\"{c.element}\" ilişki tipi eklenir (\"{p.get('label_tr')}\", etki yönü: "
                f"{IMPACT_TR.get(str(p.get('impact')), p.get('impact'))})")
    if c.op == "modify_relationship_type":
        parts = []
        if "impact" in p:
            parts.append(f"etki yönü → {IMPACT_TR.get(str(p['impact']), p['impact'])}")
        if "label_tr" in p:
            parts.append(f"Türkçe ad → \"{p['label_tr']}\"")
        return f"\"{c.element}\" ilişki tipi değişir: " + ", ".join(parts)
    if c.op == "add_relation_rule":
        return f"İzinli ilişki eklenir: {p.get('parent')} --{p.get('type')}--> {p.get('child')}"
    if c.op == "remove_relation_rule":
        return f"İzinli ilişki kaldırılır: {p.get('parent')} --{p.get('type')}--> {p.get('child')}"
    if c.op == "set_relation_enforcement":
        from .relations import ENFORCEMENT_TR
        mode = str(p.get("enforcement"))
        return f"İlişki kurallarının uygulama kipi: {ENFORCEMENT_TR.get(mode, mode)}"
    if c.op == "set_policy":
        from .policy_edit import policy_summary  # döngüsel içe aktarmayı önler
        return policy_summary(c.table, c.element, p)
    if c.op == "set_process":
        from .process_edit import process_summary
        return process_summary(c.table, c.element, p)
    return c.op  # pragma: no cover


def _find_class(md: Any, name: str) -> dict[str, Any] | None:
    return next((c for c in md.classes if c["name"] == name), None)


def _descendants(md: Any, name: str) -> list[str]:
    return [c["name"] for c in md.classes if name in md.hierarchy.ancestors(c["name"]) and c["name"] != name]


def apply_changes(md: Any, changes: Iterable[Change]) -> Any:
    """Değişiklikleri metadata'nın kopyasına uygular ve sonucu tam doğrulamadan geçirir.

    Hata varsa ``ChangeError`` (tüm iletilerle); başarıda yeni ``Metadata`` döner. Girdi değişmez.
    """
    from .metadata import validate  # döngüsel içe aktarmayı önler

    def rebuild(base: Any, **kw: Any) -> Any:
        # Bütün alanlar taşınır (yeni bir metadata dosyası eklendiğinde unutulmasın: önce öncelik ve saklama
        # politikaları değişiklik setinden sonra sessizce boşalıyordu); sınıf hiyerarşisi yeniden kurulur.
        return dataclasses.replace(base, applied_changes=(), **kw)

    cur = rebuild(md, classes=copy.deepcopy(md.classes), choices=copy.deepcopy(md.choices),
                  data_sources=copy.deepcopy(md.data_sources), reconciliation=copy.deepcopy(md.reconciliation),
                  identification=copy.deepcopy(md.identification),
                  relationship_types=copy.deepcopy(md.relationship_types),
                  relationship_rules=copy.deepcopy(md.relationship_rules or {}),
                  verification=copy.deepcopy(md.verification or {}))
    errors: list[str] = []
    for i, c in enumerate(changes, 1):
        where = f"{i}. işlem ({OP_TR.get(c.op, c.op)})"
        p = dict(c.payload)
        try:
            if c.op == "add_class":
                if not _CUSTOM.match(c.table):
                    raise ChangeError([f"{where}: sınıf adı u_ ile başlamalı (küçük harf, rakam, alt çizgi)"])
                if _find_class(cur, c.table):
                    raise ChangeError([f"{where}: bu sınıf zaten var"])
                parent = p.get("parent")
                if not _find_class(cur, str(parent)):
                    raise ChangeError([f"{where}: üst sınıf tanımsız"])
                if not (isinstance(p.get("label_tr"), str) and 1 <= len(p["label_tr"].strip()) <= 80):
                    raise ChangeError([f"{where}: Türkçe etiket zorunlu (en fazla 80 karakter)"])
                cur.classes.append({"name": c.table, "label": p.get("label") or p["label_tr"].strip(),
                                    "label_tr": p["label_tr"].strip(), "extends": parent, "fields": []})
                cur = rebuild(cur)
            elif c.op == "add_field":
                cls = _find_class(cur, c.table)
                if cls is None:
                    raise ChangeError([f"{where}: sınıf tanımsız"])
                if not (c.element and _CUSTOM.match(c.element)):
                    raise ChangeError([f"{where}: alan adı u_ ile başlamalı (küçük harf, rakam, alt çizgi)"])
                if c.element in cur.fields_of(c.table) or any(
                        c.element in cur.fields_of(d, inherited=False) for d in _descendants(cur, c.table)):
                    raise ChangeError([f"{where}: bu ad sınıfta veya alt sınıflarında zaten kullanılıyor"])
                ftype = p.get("type")
                if ftype not in FIELD_TYPES:
                    raise ChangeError([f"{where}: alan tipi geçersiz"])
                label = p.get("label_tr")
                if not (isinstance(label, str) and 1 <= len(label.strip()) <= 80):
                    raise ChangeError([f"{where}: Türkçe etiket zorunlu (en fazla 80 karakter)"])
                sens = p.get("sensitivity", "internal")
                if sens not in SENSITIVITIES:
                    raise ChangeError([f"{where}: hassasiyet geçersiz"])
                field: dict[str, Any] = {"name": c.element, "type": ftype, "label_tr": label.strip(), "storage": "jsonb",
                                         "sensitivity": sens}
                if ftype == "string":
                    ml = p.get("max_length", 255)
                    if not isinstance(ml, int) or isinstance(ml, bool) or not 1 <= ml <= 4000:
                        raise ChangeError([f"{where}: uzunluk 1–4000 olmalı"])
                    field["max_length"] = ml
                    if p.get("choice"):
                        field["choice"] = True
                if ftype == "reference":
                    ref = p.get("reference")
                    if ref not in {t["name"] for t in cur.reference_tables}:
                        raise ChangeError([f"{where}: referans tablosu tanımsız"])
                    field["reference"] = ref
                cls.setdefault("fields", []).append(field)
            elif c.op in ("modify_field", "deprecate_field"):
                cls = _find_class(cur, c.table)
                field = next((f for f in (cls or {}).get("fields") or [] if f["name"] == c.element), None)
                if field is None:
                    raise ChangeError([f"{where}: alan bu sınıfta tanımlı değil (kalıtılan alan, tanımlandığı sınıfta değiştirilir)"])
                if c.op == "deprecate_field":
                    if field.get("storage", "jsonb") != "jsonb":
                        raise ChangeError([f"{where}: fiziksel kolon (çekirdek alan) kullanımdan kaldırılamaz"])
                    field["deprecated"] = True
                else:
                    unknown = set(p) - {"label_tr", "sensitivity", "max_length", "choice"}
                    if unknown or not p:
                        raise ChangeError([f"{where}: yalnızca etiket, hassasiyet, uzunluk ve seçim listesi değiştirilebilir"])
                    if "choice" in p:
                        # Serbest metin → seçim listesi (M1.5): yalnız Evren'in kendi metin alanı; ServiceNow alanının tipi
                        # değişmez. Geri dönüş yok: liste dışı yazım zaten saklandığı için gerek de yok.
                        if p["choice"] is not True:
                            raise ChangeError([f"{where}: seçim listesi yalnızca açılır (choice: true); kaldırılamaz"])
                        if field.get("type") != "string" or field.get("storage", "jsonb") != "jsonb" \
                                or not _CUSTOM.match(c.element or ""):
                            raise ChangeError([f"{where}: yalnızca Evren'in u_ önekli metin alanı seçim listesine çevrilir"])
                        if field.get("choice"):
                            raise ChangeError([f"{where}: alan zaten seçim listeli"])
                        field["choice"] = True
                    if "label_tr" in p:
                        if not (isinstance(p["label_tr"], str) and 1 <= len(p["label_tr"].strip()) <= 80):
                            raise ChangeError([f"{where}: Türkçe etiket 1–80 karakter olmalı"])
                        field["label_tr"] = p["label_tr"].strip()
                    if "sensitivity" in p:
                        if p["sensitivity"] not in SENSITIVITIES:
                            raise ChangeError([f"{where}: hassasiyet geçersiz"])
                        field["sensitivity"] = p["sensitivity"]
                    if "max_length" in p:
                        ml = p["max_length"]
                        if field.get("type") != "string" or not isinstance(ml, int) or isinstance(ml, bool) \
                                or ml < int(field.get("max_length", 255)) or ml > 4000:
                            raise ChangeError([f"{where}: uzunluk yalnızca metin alanında ve yalnızca artırılabilir (en fazla 4000)"])
                        field["max_length"] = ml
            elif c.op == "add_choice":
                fdef = cur.fields_of(c.table).get(str(c.element)) if _find_class(cur, c.table) else None
                if not fdef or not fdef.get("choice"):
                    raise ChangeError([f"{where}: seçim listeli bir alan değil"])
                table = fdef["_table"]
                value, label = p.get("value"), p.get("label_tr")
                if not (isinstance(value, str | int) and str(value).strip() and isinstance(label, str) and label.strip()):
                    raise ChangeError([f"{where}: değer ve Türkçe etiket zorunlu"])
                if set(p) - {"value", "label_tr", "label", "dependent_value", "sequence"}:
                    raise ChangeError([f"{where}: yalnızca değer, etiket, üst değer ve sıra verilir"])
                if len(str(value).strip()) > 100 or len(label.strip()) > 80:
                    raise ChangeError([f"{where}: değer en çok 100, etiket en çok 80 karakter"])
                entry = next((ch for ch in cur.choices if ch["table"] == table and ch["element"] == c.element), None)
                if entry is None:
                    entry = {"table": table, "element": c.element, "values": []}
                    cur.choices.append(entry)
                if any(str(v["value"]) == str(value) for v in entry["values"]):
                    raise ChangeError([f"{where}: bu değer listede zaten var"])
                folded = ascii_fold(str(value)).strip().lower()
                if any(folded in {ascii_fold(a).strip().lower() for a in v.get("aliases") or []} for v in entry["values"]):
                    raise ChangeError([f"{where}: bu değer başka bir değerin eşlenen eski değeri; önce oradan kaldırın"])
                item: dict[str, Any] = {"value": value, "label": p.get("label") or label.strip(), "label_tr": label.strip()}
                dep = entry.get("depends_on")
                if dep:
                    parent = cur.choice_list(table, dep) or {"values": []}
                    pv = p.get("dependent_value")
                    if str(pv) not in {str(v["value"]) for v in parent["values"]}:
                        raise ChangeError([f"{where}: bu liste {dep} alanına bağlı; geçerli bir üst değer seçin"])
                    item["dependent_value"] = str(pv)
                elif p.get("dependent_value") is not None:
                    raise ChangeError([f"{where}: bu liste bağımlı değil; üst değer verilmez"])
                seq = p.get("sequence")
                if seq is not None and not (isinstance(seq, int) and not isinstance(seq, bool) and 0 <= seq <= 100000):
                    raise ChangeError([f"{where}: sıra 0–100000 arası tam sayı olmalı"])
                item["sequence"] = seq if seq is not None else _next_sequence(entry["values"])
                entry["values"].append(item)
                _sort_choices(entry)
            elif c.op == "modify_choice":
                _apply_modify_choice(cur, c, p, where)
            elif c.op == "add_data_source":
                if not (c.element and _SOURCE.match(c.element)):
                    raise ChangeError([f"{where}: veri kaynağı adı geçersiz"])
                if any(s["name"] == c.element for s in cur.data_sources):
                    raise ChangeError([f"{where}: bu veri kaynağı zaten var"])
                role = p.get("role")
                if role not in {r["name"] for r in cur.source_roles}:
                    raise ChangeError([f"{where}: kaynak rolü tanımsız"])
                label = p.get("label_tr")
                if not (isinstance(label, str) and 1 <= len(label.strip()) <= 80):
                    raise ChangeError([f"{where}: Türkçe etiket zorunlu"])
                ranks = [int(s.get("role_rank", 1)) for s in cur.data_sources if s.get("role") == role]
                cur.data_sources.append({"name": c.element, "label_tr": label.strip(), "role": role,
                                         "role_rank": max(ranks, default=0) + 1, "lifecycle": "shadow",
                                         "connector": p.get("connector") or None, "mappings": list(p.get("mappings") or [])})
            elif c.op == "set_source_lifecycle":
                src = next((s for s in cur.data_sources if s["name"] == c.element), None)
                if src is None:
                    raise ChangeError([f"{where}: veri kaynağı tanımsız"])
                current = src.get("lifecycle", "active")
                target = p.get("lifecycle")
                if target not in TRANSITIONS.get(current, ()):
                    allowed = ", ".join(LIFECYCLE_TR[t] for t in TRANSITIONS.get(current, ())) or "yok"
                    raise ChangeError([f"{where}: {LIFECYCLE_TR.get(current, current)} → {LIFECYCLE_TR.get(str(target), target)} "
                                       f"geçişine izin yok (izinli: {allowed})"])
                src["lifecycle"] = target
                if p.get("role_rank") is not None:
                    rank = p["role_rank"]
                    if not isinstance(rank, int) or isinstance(rank, bool) or not 1 <= rank <= 99:
                        raise ChangeError([f"{where}: rol sırası 1–99 olmalı"])
                    src["role_rank"] = rank
            elif c.op in RULE_OPERATIONS:
                _apply_rule(cur, c, p, where)
            elif c.op in RELATION_OPERATIONS:
                _apply_relation(cur, c, p, where)
            elif c.op in POLICY_OPERATIONS:
                from .policy_edit import apply_policy  # döngüsel içe aktarmayı önler
                try:
                    apply_policy(cur, c.table, c.element, p)
                except ValueError as exc:
                    raise ChangeError([f"{where}: {e}" for e in exc.args[0]]) from None
            elif c.op in PROCESS_OPERATIONS:
                from .process_edit import apply_process
                try:
                    apply_process(cur, c.table, c.element, p)
                except ValueError as exc:
                    raise ChangeError([f"{where}: {e}" for e in exc.args[0]]) from None
        except ChangeError as exc:
            errors.extend(exc.errors)
    if errors:
        raise ChangeError(errors)
    result = rebuild(cur)
    report = validate(result)
    if report.errors:
        raise ChangeError([f"Doğrulama: {e}" for e in report.errors])
    return result


def _apply_relation(cur: Any, c: Change, p: Mapping[str, Any], where: str) -> None:
    """İlişki modeli işlemi (F1-22): ``cur.relationship_types`` / ``cur.relationship_rules`` yerinde değişir.

    Tip adı ServiceNow anahtarıdır, değişmez; yalnızca Türkçe ad ve etki yönü değişir. Kural eklenirken aynı tipte ters
    yönlü kural varsa reddedilir (yön ebeveyn tanımlayıcının ağzından okunur, ADR-0019). Tam doğrulama sonda."""
    from .metadata import IMPACT_DIRECTIONS  # döngüsel içe aktarmayı önler

    types = cur.relationship_types
    rules = cur.relationship_rules.setdefault("rules", [])
    if c.op == "set_relation_enforcement":
        # Uygulama kipi (C2.4): kapalı, uyar, zorla — kural listesine dokunmaz
        from .relations import ENFORCEMENT_MODES

        mode = p.get("enforcement")
        if c.table != "cmdb_rel_rule" or set(p) != {"enforcement"} or mode not in ENFORCEMENT_MODES:
            raise ChangeError([f"{where}: uygulama kipi off, warn ya da enforce olmalı"])
        if cur.relationship_rules.get("enforcement", "warn") == mode:
            raise ChangeError([f"{where}: uygulama kipi zaten bu"])
        cur.relationship_rules["enforcement"] = mode
        return

    def label_ok(v: Any) -> bool:
        return isinstance(v, str) and bool(_REL_NAME.match(v.strip()))

    if c.op == "add_relationship_type":
        if c.table != "cmdb_rel_type" or not (c.element and _REL_NAME.match(c.element)):
            raise ChangeError([f"{where}: tip adı \"ebeveyn tanımlayıcı::çocuk tanımlayıcı\" biçiminde olmalı "
                               "(her yan 2–40 karakter; harf, rakam, boşluk, tire)"])
        if any(t["name"].casefold() == c.element.casefold() for t in types):
            raise ChangeError([f"{where}: bu ilişki tipi zaten var"])
        if set(p) - {"label_tr", "impact"} or not label_ok(p.get("label_tr")):
            raise ChangeError([f"{where}: Türkçe ad \"ebeveyn::çocuk\" biçiminde zorunlu"])
        if p.get("impact") not in IMPACT_DIRECTIONS:
            raise ChangeError([f"{where}: etki yönü parent, child veya none olmalı"])
        types.append({"name": c.element, "label_tr": p["label_tr"].strip(), "impact": p["impact"]})
        return
    if c.op == "modify_relationship_type":
        t = next((x for x in types if x["name"] == c.element), None)
        if t is None:
            raise ChangeError([f"{where}: ilişki tipi tanımsız"])
        if not p or set(p) - {"label_tr", "impact"}:
            raise ChangeError([f"{where}: yalnızca Türkçe ad ve etki yönü değiştirilebilir (tip adı ServiceNow anahtarıdır)"])
        if "label_tr" in p and not label_ok(p["label_tr"]):
            raise ChangeError([f"{where}: Türkçe ad \"ebeveyn::çocuk\" biçiminde olmalı"])
        if "impact" in p and p["impact"] not in IMPACT_DIRECTIONS:
            raise ChangeError([f"{where}: etki yönü parent, child veya none olmalı"])
        if all(t.get(k) == v for k, v in p.items()):
            raise ChangeError([f"{where}: değişiklik yok (değerler aynı)"])
        t.update({k: (v.strip() if isinstance(v, str) else v) for k, v in p.items()})
        return
    triple = (p.get("parent"), p.get("type"), p.get("child"))
    if c.table != "cmdb_rel_rule" or not all(isinstance(x, str) and x for x in triple):
        raise ChangeError([f"{where}: ebeveyn sınıf, ilişki tipi ve çocuk sınıf zorunlu"])
    existing = next((r for r in rules if (r["parent"], r["type"], r["child"]) == triple), None)
    if c.op == "remove_relation_rule":
        if existing is None:
            raise ChangeError([f"{where}: böyle bir izinli ilişki kuralı yok"])
        rules.remove(existing)
        # ServiceNow belgesiyle doğrulama kaydı (F0-07) temel öğeyi anlatır; onaylı setle kaldırılan kuralın kaydı da düşer
        # (kararın kaydı yayınlanan değişiklik setidir, Git'te)
        key = f"{triple[0]} --{triple[1]}--> {triple[2]}"
        ledger = cur.verification or {}
        if ledger.get("items"):
            ledger["items"] = [i for i in ledger["items"] if not (i.get("kind") == "relationship_rules"
                                                                    and str(i.get("key")) == key)]
        return
    parent, rtype, child = triple
    if set(p) - {"parent", "type", "child", "description"}:
        raise ChangeError([f"{where}: tanımsız alan"])
    if parent not in cur.class_map or child not in cur.class_map:
        raise ChangeError([f"{where}: sınıf tanımsız"])
    if rtype not in {t["name"] for t in types}:
        raise ChangeError([f"{where}: ilişki tipi tanımsız"])
    if existing is not None:
        raise ChangeError([f"{where}: bu kural zaten var"])
    from .relations import RelationRules

    verdict = RelationRules.from_metadata(cur.relationship_rules, cur.hierarchy).check(parent, rtype, child)
    if verdict.outcome == "reversed" and verdict.rule is not None:
        r = verdict.rule
        raise ChangeError([f"{where}: aynı tipte ters yönlü kural var ({r.parent} --{r.type}--> {r.child}); yön ebeveyn "
                           "tanımlayıcının ağzından okunur, ikisi birlikte olamaz"])
    desc = p.get("description")
    if desc is not None and not (isinstance(desc, str) and len(desc.strip()) <= 200):
        raise ChangeError([f"{where}: açıklama en fazla 200 karakter"])
    rule: dict[str, Any] = {"parent": parent, "type": rtype, "child": child}
    if isinstance(desc, str) and desc.strip():
        rule["description"] = desc.strip()
    rules.append(rule)


def _int_in(value: Any, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _apply_rule(cur: Any, c: Change, p: Mapping[str, Any], where: str) -> None:
    """Kural işlemi (K1.2): ``cur.reconciliation`` yerinde değişir; tam doğrulamayı ``apply_changes`` sonunda yapar
    (kural 5 yönetişim alanları, rol tanımlı ve öznitelik yazıyor, alan sınıfta var)."""
    from .metadata import _product_words  # döngüsel içe aktarmayı önler

    rec = cur.reconciliation
    if c.table not in cur.hierarchy:
        raise ChangeError([f"{where}: sınıf tanımsız"])
    if c.op == "set_identification_rule":
        _apply_identification(cur, c, p, where, _product_words(cur))
        return
    roles = {r["name"] for r in cur.source_roles}
    if c.op == "set_reconciliation_rule" and p.get("remove") is True:
        attrs = p.get("attributes")
        if set(p) - {"attributes", "remove"} or not (isinstance(attrs, list) and attrs):
            raise ChangeError([f"{where}: kaldırmada yalnızca kuralın alanları verilir"])
        rules = rec.setdefault("rules", [])
        same = next((r for r in rules if r["applies_to"] == c.table and isinstance(r.get("attributes"), list)
                     and set(r["attributes"]) == set(attrs)), None)
        if same is None:
            raise ChangeError([f"{where}: kaldırılacak uzlaştırma kuralı yok"])
        rules.remove(same)
        return
    if c.op == "set_reconciliation_rule":
        unknown = set(p) - {"attributes", "priorities", "description"}
        if unknown:
            raise ChangeError([f"{where}: yalnızca alanlar, öncelikler ve açıklama verilir"])
        attrs = p.get("attributes")
        if not (isinstance(attrs, list) and attrs and all(isinstance(a, str) and a for a in attrs)) or len(attrs) > 60:
            raise ChangeError([f"{where}: en az bir alan adı verilmeli ('*' kullanılamaz)"])
        if len(set(attrs)) != len(attrs) or "*" in attrs:
            raise ChangeError([f"{where}: alan listesi tekrarsız olmalı ve '*' içermemeli"])
        prios = p.get("priorities")
        if not (isinstance(prios, Mapping) and prios):
            raise ChangeError([f"{where}: en az bir rol önceliği verilmeli"])
        for role, prio in prios.items():
            if role not in roles:
                raise ChangeError([f"{where}: kaynak rolü tanımsız (ürün veya veri kaynağı adı değil, rol yazılır)"])
            if not _int_in(prio, *PRIORITY_RANGE):
                raise ChangeError([f"{where}: öncelik {PRIORITY_RANGE[0]}–{PRIORITY_RANGE[1]} arası tam sayı olmalı"])
        desc = p.get("description")
        if desc is not None and not (isinstance(desc, str) and 3 <= len(desc.strip()) <= 120):
            raise ChangeError([f"{where}: açıklama 3–120 karakter olmalı"])
        if isinstance(desc, str):
            words = [w for w in _product_words(cur) if w.casefold() in desc.casefold()]
            if words:
                raise ChangeError([f"{where}: açıklama ürün veya veri kaynağı adı içermemeli; kural role yazılır (kural 8)"])
        rules = rec.setdefault("rules", [])
        same = next((r for r in rules if r["applies_to"] == c.table and isinstance(r.get("attributes"), list)
                     and set(r["attributes"]) == set(attrs)), None)
        if same is None:
            overlap = sorted({a for r in rules if r["applies_to"] == c.table and isinstance(r.get("attributes"), list)
                              for a in r["attributes"]} & set(attrs))
            if overlap:
                raise ChangeError([f"{where}: {', '.join(overlap)} bu sınıfta başka bir kuralda; aynı alan iki kurala "
                                   "konamaz (o kuralı değiştirin)"])
            if not isinstance(desc, str):
                raise ChangeError([f"{where}: yeni kural için açıklama zorunlu"])
            rules.append({"applies_to": c.table, "description": desc.strip(), "attributes": list(attrs),
                          "priorities": {r: int(v) for r, v in prios.items()}})
        else:
            same["priorities"] = {r: int(v) for r, v in prios.items()}
            if isinstance(desc, str):
                same["description"] = desc.strip()
    elif c.op == "set_refresh_rule":
        role = c.element
        if role not in roles:
            raise ChangeError([f"{where}: kaynak rolü tanımsız"])
        items = rec.setdefault("data_refresh", [])
        existing = next((d for d in items if d["applies_to"] == c.table and d["role"] == role), None)
        if p.get("remove") is True:
            if existing is None:
                raise ChangeError([f"{where}: kaldırılacak tazeleme kuralı yok"])
            items.remove(existing)
            return
        if set(p) - {"effective_days"} or not _int_in(p.get("effective_days"), 1, 90):
            raise ChangeError([f"{where}: süre 1–90 gün arası tam sayı olmalı"])
        if existing is None:
            items.append({"applies_to": c.table, "role": role, "effective_days": p["effective_days"]})
        else:
            existing["effective_days"] = p["effective_days"]
    elif c.op == "set_staleness_rule":
        items = rec.setdefault("staleness", [])
        existing = next((s for s in items if s["applies_to"] == c.table), None)
        if p.get("remove") is True:
            if existing is None:
                raise ChangeError([f"{where}: kaldırılacak eskime kuralı yok"])
            items.remove(existing)
            return
        if set(p) - {"stale_after_days", "absent_candidate_after_days"}:
            raise ChangeError([f"{where}: yalnızca eskime ve aday eşikleri verilir"])
        stale, cand = p.get("stale_after_days"), p.get("absent_candidate_after_days")
        if not (_int_in(stale, 1, 365) and _int_in(cand, 2, 730) and cand > stale):
            raise ChangeError([f"{where}: eşikler 1–365 ve 2–730 gün; aday eşiği eskime eşiğinden büyük olmalı"])
        if existing is None:
            items.append({"applies_to": c.table, "stale_after_days": stale, "absent_candidate_after_days": cand,
                          "require_all_sources_absent": True})
        else:
            existing.update({"stale_after_days": stale, "absent_candidate_after_days": cand})


#: Bir tanımlama kuralında en çok girdi ve girdide en çok öznitelik
MAX_ID_ENTRIES, MAX_ID_ATTRIBUTES = 10, 6


def _apply_identification(cur: Any, c: Change, p: Mapping[str, Any], where: str, products: Iterable[str]) -> None:
    """Tanımlama kuralının girdileri (K1.2b). Var olan girdi aynı alanlarla kalırsa kökeni (ServiceNow IRE / Evren
    uzantısı) korunur; panelden eklenen yeni girdi Evren uzantısıdır. Bağımlı kuralda (ADR-0029) yalnız girdiler değişir:
    üst bağlam ve kapsam olduğu gibi kalır, öznitelik sınıfın (ya da atalarının) alanı olmalıdır, çünkü yerel anahtar
    kaydın özniteliklerinden kurulur (C1.8, ADR-0089)."""
    from .identity.rules import ATTRIBUTE_KEY_TYPES  # döngüsel içe aktarmayı önler

    if p.get("remove") is True:
        if set(p) - {"remove"}:
            raise ChangeError([f"{where}: kaldırmada başka alan verilmez"])
        rule = next((r for r in cur.identification if r["applies_to"] == c.table), None)
        if rule is None:
            raise ChangeError([f"{where}: bu sınıfın kendi tanımlama kuralı yok"])
        if not rule.get("independent", True):
            raise ChangeError([f"{where}: bağımlı kural kaldırılamaz; üst bağlamı olmadan bu sınıfın kaydı tanınamaz "
                               "(girdileri değiştirilebilir)"])
        cur.identification.remove(rule)
        return
    if set(p) - {"entries", "description"}:
        raise ChangeError([f"{where}: yalnızca girdiler ve açıklama verilir"])
    entries = p.get("entries")
    if not (isinstance(entries, list) and 1 <= len(entries) <= MAX_ID_ENTRIES):
        raise ChangeError([f"{where}: 1–{MAX_ID_ENTRIES} girdi verilmeli"])
    rule = next((r for r in cur.identification if r["applies_to"] == c.table), None)
    dependent = rule is not None and not rule.get("independent", True)
    class_fields = cur.fields_of(c.table) if dependent else {}
    old = {tuple(e["attributes"]): e for e in (rule or {}).get("entries", [])}
    seen: set[int] = set()
    out = []
    for i, e in enumerate(entries, 1):
        if not isinstance(e, Mapping) or set(e) - {"priority", "attributes"}:
            raise ChangeError([f"{where}: {i}. girdi yalnızca öncelik ve öznitelik içerir"])
        prio, attrs = e.get("priority"), e.get("attributes")
        if not _int_in(prio, 1, 9999) or prio in seen:
            raise ChangeError([f"{where}: {i}. girdi önceliği 1–9999 arası ve tekrarsız olmalı"])
        seen.add(prio)
        if not (isinstance(attrs, list) and 1 <= len(attrs) <= MAX_ID_ATTRIBUTES and len(set(attrs)) == len(attrs)
                and all(isinstance(a, str) for a in attrs)):
            raise ChangeError([f"{where}: {i}. girdi 1–{MAX_ID_ATTRIBUTES} tekrarsız öznitelik içermeli"])
        unknown = [a for a in attrs if a not in ATTRIBUTE_KEY_TYPES]
        if unknown:
            raise ChangeError([f"{where}: {i}. girdide desteklenmeyen öznitelik: {', '.join(unknown)}"])
        if not any(ATTRIBUTE_KEY_TYPES[a] for a in attrs):
            raise ChangeError([f"{where}: {i}. girdi en az bir kimlik anahtarı içermeli (seri tipi tek başına anahtar değil)"])
        missing = [a for a in attrs if dependent and a not in class_fields]
        if missing:
            raise ChangeError([f"{where}: {i}. girdide bu sınıfta tanımlı olmayan alan: {', '.join(missing)} (bağımlı "
                               "kuralın yerel anahtarı kaydın alanlarından kurulur)"])
        prior = old.get(tuple(attrs))
        item: dict[str, Any] = {"priority": prio, "attributes": list(attrs)}
        if prior is None or prior.get("evren_extension"):
            item["evren_extension"] = True
        if prior is not None and prior.get("search_table"):
            item["search_table"] = prior["search_table"]
        out.append(item)
    if len({tuple(x["attributes"]) for x in out}) != len(out):
        raise ChangeError([f"{where}: aynı öznitelik kümesi iki girdide olamaz"])
    desc = p.get("description")
    if desc is not None:
        if not (isinstance(desc, str) and 3 <= len(desc.strip()) <= 160):
            raise ChangeError([f"{where}: açıklama 3–160 karakter olmalı"])
        if any(w.casefold() in desc.casefold() for w in products):
            raise ChangeError([f"{where}: açıklama ürün veya veri kaynağı adı içermemeli; kural role yazılır (kural 8)"])
    if rule is None:
        if not isinstance(desc, str):
            raise ChangeError([f"{where}: yeni tanımlama kuralı için açıklama zorunlu"])
        cur.identification.append({"applies_to": c.table, "description": desc.strip(), "independent": True,
                                   "entries": out})
    else:
        rule["entries"] = out
        if isinstance(desc, str):
            rule["description"] = desc.strip()


def _seq_of(values: list[dict[str, Any]]) -> list[int]:
    return [int(v.get("sequence", (i + 1) * 10)) for i, v in enumerate(values)]


def _next_sequence(values: list[dict[str, Any]]) -> int:
    return max(_seq_of(values), default=0) + 10


def _sort_choices(entry: dict[str, Any]) -> None:
    """Liste sırası görüntü sırasıdır: açık sırası olmayan değer bulunduğu yerin sırasını alır (1. değer 10), sonra
    sıraya göre dizilir (kararlı). Tohum SQL'i ve arayüz aynı sırayı görür."""
    for v, seq in zip(entry["values"], _seq_of(entry["values"]), strict=True):
        v["sequence"] = seq
    entry["values"].sort(key=lambda v: int(v["sequence"]))


def _apply_modify_choice(cur: Any, c: Change, p: Mapping[str, Any], where: str) -> None:
    """Seçim değerinin etiketi, sırası, kullanımdan kaldırılması ve eşlenen eski değerleri (C1.8b, ADR-0090). Kod
    (ServiceNow'da saklanan değer) ve üst değer değişmez: kayıtlarda, replikada ve kurallarda anlamı aynı kalır."""
    from .metadata import MAX_CHOICE_ALIASES  # döngüsel içe aktarmayı önler

    fdef = cur.fields_of(c.table).get(str(c.element)) if _find_class(cur, c.table) else None
    if not fdef or not fdef.get("choice"):
        raise ChangeError([f"{where}: seçim listeli bir alan değil"])
    entry = cur.choice_list(fdef["_table"], str(c.element))
    value = p.get("value")
    item = next((v for v in (entry or {}).get("values", []) if str(v["value"]) == str(value)), None)
    if item is None:
        raise ChangeError([f"{where}: listede böyle bir değer yok"])
    allowed = {"value", "label_tr", "label", "sequence", "inactive", "aliases"}
    if set(p) - allowed:
        raise ChangeError([f"{where}: kod ve üst değer değiştirilemez; yalnızca etiket, sıra, kullanım ve eşlenen eski "
                           "değerler değişir"])
    if len(set(p) - {"value"}) == 0:
        raise ChangeError([f"{where}: değişecek bir şey verilmedi"])
    for key, limit in (("label_tr", 80), ("label", 80)):
        if key in p:
            text = p[key]
            if not (isinstance(text, str) and 1 <= len(text.strip()) <= limit):
                raise ChangeError([f"{where}: etiket 1–{limit} karakter olmalı"])
            item[key] = text.strip()
    if "sequence" in p:
        seq = p["sequence"]
        if not (isinstance(seq, int) and not isinstance(seq, bool) and 0 <= seq <= 100000):
            raise ChangeError([f"{where}: sıra 0–100000 arası tam sayı olmalı"])
        item["sequence"] = seq
    if "inactive" in p:
        if not isinstance(p["inactive"], bool):
            raise ChangeError([f"{where}: kullanım durumu true/false olmalı"])
        if p["inactive"]:
            item["inactive"] = True
        else:
            item.pop("inactive", None)
    if "aliases" in p:
        aliases = p["aliases"]
        if not (isinstance(aliases, list) and len(aliases) <= MAX_CHOICE_ALIASES
                and all(isinstance(a, str) and 1 <= len(a.strip()) <= 255 for a in aliases)):
            raise ChangeError([f"{where}: eşlenen eski değerler en çok {MAX_CHOICE_ALIASES} metin (1–255 karakter)"])
        clean = list(dict.fromkeys(a.strip() for a in aliases))
        own = {ascii_fold(str(v["value"])).strip().lower(): str(v["value"]) for v in entry["values"]}
        others = {ascii_fold(a).strip().lower(): str(v["value"]) for v in entry["values"]
                  if str(v["value"]) != str(value) for a in v.get("aliases") or []}
        for a in clean:
            k = ascii_fold(a).strip().lower()
            if own.get(k, str(value)) != str(value):
                raise ChangeError([f"{where}: '{a}' listede ayrı bir değer; eski değer olarak eşlenemez"])
            if k in others:
                raise ChangeError([f"{where}: '{a}' zaten \"{others[k]}\" değerine eşli"])
        if clean:
            item["aliases"] = clean
        else:
            item.pop("aliases", None)
    _sort_choices(entry)


def rule_target(c: Change) -> tuple[str, ...] | None:
    """İşlemin dokunduğu kural (aynı kurala dokunan iki işlem aynı anahtarı verir); kural işlemi değilse ``None``."""
    if c.op == "set_reconciliation_rule":
        return ("reconciliation", c.table, ",".join(sorted(c.payload.get("attributes") or [])))
    if c.op == "set_refresh_rule":
        return ("refresh", c.table, str(c.element))
    if c.op == "set_staleness_rule":
        return ("staleness", c.table)
    if c.op == "set_identification_rule":
        return ("identification", c.table)
    if c.op in ("add_relation_rule", "remove_relation_rule"):
        p = c.payload
        return ("relation_rule", str(p.get("parent")), str(p.get("type")), str(p.get("child")))
    if c.op == "set_relation_enforcement":
        return ("relation_enforcement",)
    if c.op in ("add_relationship_type", "modify_relationship_type"):
        return ("relation_type", str(c.element))
    if c.op in POLICY_OPERATIONS:
        return ("policy", c.table, str(c.element))
    if c.op in PROCESS_OPERATIONS:
        return ("process", c.table, str(c.element))
    if c.op == "modify_choice":
        return ("choice", c.table, str(c.element), str(c.payload.get("value")))
    return None


def _inverse(md: Any, c: Change) -> Change:
    """Tek bir kural veya ilişki işleminin tersi: ``md`` işlemden hemen önceki metadata."""
    from .metadata import _product_words  # döngüsel içe aktarmayı önler

    def desc(text: Any) -> str:
        # Temel dosyadaki açıklama ürün adı içerebilir; panelden gelen işlemde bu reddedilir (kural 8)
        t = str(text or "").strip()
        if not (3 <= len(t) <= 120) or any(w.casefold() in t.casefold() for w in _product_words(md)):
            return "Önceki sürüme dönüş"
        return t

    p = c.payload
    if c.op in POLICY_OPERATIONS:
        from .policy_edit import policy_inverse
        return Change(c.op, c.table, c.element, policy_inverse(md, c.table, c.element))
    if c.op in PROCESS_OPERATIONS:
        from .process_edit import process_inverse
        return Change(c.op, c.table, c.element, process_inverse(md, c.table, c.element))
    if c.op == "modify_choice":
        # Yalnız değiştirilen anahtarlar önceki değerleriyle döner (kod aynı; etiket yoksa kod etiket olur)
        fdef = md.fields_of(c.table).get(str(c.element)) or {}
        entry = md.choice_list(fdef.get("_table", c.table), str(c.element)) or {"values": []}
        seqs = {str(v["value"]): s for v, s in zip(entry["values"], _seq_of(entry["values"]), strict=True)}
        old_v = next(v for v in entry["values"] if str(v["value"]) == str(p["value"]))
        back_choice: dict[str, Any] = {"value": old_v["value"]}
        for key in p:
            if key == "inactive":
                back_choice[key] = bool(old_v.get("inactive", False))
            elif key == "aliases":
                back_choice[key] = list(old_v.get("aliases") or [])
            elif key == "sequence":
                back_choice[key] = int(seqs[str(old_v["value"])])
            elif key in ("label_tr", "label"):
                back_choice[key] = str(old_v.get(key) or old_v.get("label") or old_v["value"])[:80]
        return Change(c.op, c.table, c.element, back_choice)
    if c.op == "add_relation_rule":
        return Change("remove_relation_rule", "cmdb_rel_rule", None,
                      {"parent": p["parent"], "type": p["type"], "child": p["child"]})
    if c.op == "remove_relation_rule":
        old = next(r for r in (md.relationship_rules or {}).get("rules") or []
                   if (r["parent"], r["type"], r["child"]) == (p["parent"], p["type"], p["child"]))
        back_rule: dict[str, Any] = {"parent": p["parent"], "type": p["type"], "child": p["child"]}
        if old.get("description"):
            back_rule["description"] = str(old["description"])[:200]
        return Change("add_relation_rule", "cmdb_rel_rule", None, back_rule)
    if c.op == "set_relation_enforcement":
        return Change(c.op, c.table, None, {"enforcement": (md.relationship_rules or {}).get("enforcement", "warn")})
    if c.op == "modify_relationship_type":
        old_t = next(t for t in md.relationship_types if t["name"] == c.element)
        return Change(c.op, c.table, c.element, {k: old_t.get(k, "none" if k == "impact" else "") for k in p})
    rec = md.reconciliation
    if c.op == "set_reconciliation_rule":
        attrs = sorted(p.get("attributes") or [])
        old = next((r for r in rec.get("rules", []) if r["applies_to"] == c.table
                    and isinstance(r.get("attributes"), list) and sorted(r["attributes"]) == attrs), None)
        if old is None:
            return Change(c.op, c.table, None, {"attributes": list(p.get("attributes") or []), "remove": True})
        back: dict[str, Any] = {"attributes": list(old["attributes"]), "priorities": dict(old["priorities"])}
        if p.get("remove") or "description" in p:  # yeniden ekleme açıklama ister; değişen açıklama geri gelir
            back["description"] = desc(old.get("description"))
        return Change(c.op, c.table, None, back)
    if c.op == "set_refresh_rule":
        old = next((d for d in rec.get("data_refresh", []) if d["applies_to"] == c.table and d["role"] == c.element), None)
        return Change(c.op, c.table, c.element, {"remove": True} if old is None
                      else {"effective_days": int(old["effective_days"])})
    if c.op == "set_staleness_rule":
        old = next((x for x in rec.get("staleness", []) if x["applies_to"] == c.table), None)
        return Change(c.op, c.table, None, {"remove": True} if old is None
                      else {"stale_after_days": int(old["stale_after_days"]),
                            "absent_candidate_after_days": int(old["absent_candidate_after_days"])})
    old = next((r for r in md.identification if r["applies_to"] == c.table), None)
    if old is None:
        return Change(c.op, c.table, None, {"remove": True})
    payload: dict[str, Any] = {"entries": [{"priority": int(e["priority"]), "attributes": list(e["attributes"])}
                                           for e in old.get("entries", [])]}
    if p.get("remove") or "description" in p:  # yalnız gerektiğinde (yeniden ekleme veya değişen açıklama)
        payload["description"] = desc(old.get("description"))
    return Change(c.op, c.table, None, payload)


def inverse_changes(md: Any, changes: Iterable[Change]) -> list[Change] | None:
    """Setin tersi (K1.4): ``md`` setin uygulandığı metadata. İşlemler sırayla uygulanır, her birinin tersi o anki
    duruma göre alınır ve ters sırayla döner; tersin uygulanması seti öncesine götürür. Kural dışı işlem varsa
    ``None`` (sınıf/alan eklemenin tersi yok; o setler ``git revert`` ile geri alınır, ADR-0015)."""
    items = list(changes)
    if not items or any(c.op not in _INVERTIBLE for c in items):
        return None
    out: list[Change] = []
    cur = md
    for c in items:
        out.append(_inverse(cur, c))
        cur = apply_changes(cur, [c])
    return list(reversed(out))


def render_change_file(meta: Mapping[str, Any], changes: Iterable[Change]) -> str:
    """Yayınlanan setin ``metadata/changes/`` dosyası (YAML). Başlık yorumu insan için, gövde makine için."""
    items = list(changes)
    lines = [f"# Evren değişiklik seti: {meta.get('name')}",
             f"# Hazırlayan: {meta.get('prepared_by')} · Onaylayan: {meta.get('approved_by')} · Yayın: {meta.get('published_on')}",
             "# Bu dosya arayüzde onaylanan setten üretildi; elle düzenlemeyin (yeni set açın). İşlemler:"]
    lines += [f"#   {i}. {describe(c)}" for i, c in enumerate(items, 1)]
    doc = {"change_set": meta.get("id"), "name": meta.get("name"), "description": meta.get("description"),
           "prepared_by": meta.get("prepared_by"), "approved_by": meta.get("approved_by"),
           "approved_on": meta.get("approved_on"), "published_on": meta.get("published_on"),
           "changes": [c.as_dict() for c in items]}
    return "\n".join(lines) + "\n" + yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=120)


def load_change_files(directory: Path) -> list[tuple[str, list[Change]]]:
    """``metadata/changes/*.yaml`` dosyalarını ad sırasıyla okur."""
    out = []
    if not directory.is_dir():
        return out
    for path in sorted(directory.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        try:
            out.append((path.name, parse_changes(doc.get("changes") or [])))
        except ChangeError as exc:
            raise ChangeError([f"{path.name}: {e}" for e in exc.errors]) from None
    return out
