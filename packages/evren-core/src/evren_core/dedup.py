"""Mükerrer CI giderme (D1.2b, F1-43, ADR-0094): iki CI'ın birleştirilmesinin engelleri, ana CI önerisi ve ana CI'a
aktarılacak elle girilmiş değerler.

ServiceNow deseni (Duplicate CI Remediator, Remediate Duplicate Task [reconcile_duplicate_task]): ana CI seçilir
(önerilenler: en çok ilişkisi olan, en son keşfedilen, en son güncellenen, en eski oluşturulan CI); ilişkiler ana CI'a
taşınır; mükerrerin ``duplicate_of`` alanı ana CI'ı gösterir ve mükerrer özel değerlerle tutulur (ör. emekli).

Evren'de öznitelikler kaynaklardan uzlaştırıldığı için alan alan seçim yoktur: mükerrerin kaynak kayıtları ana CI'a
taşınır ve ana CI kaynak önceliğiyle yeniden uzlaştırılır. Yalnız mükerrerde elle girilmiş ve ana CI'da boş olan değerler
ana CI'a aktarılır (ServiceNow'daki "ana CI'ın değerini koru, eksiği mükerrerden al"). Mükerrer silinmez (kural 3):
emekliye ayrılır, ``duplicate_of`` yazılır; birleştirme geri alınabilir.

API (olası mükerrerler, önizleme, istek) ve uzlaştırıcı (uygulama anında yeniden denetim) aynı kuralları kullanır.

Eşleştirme kuyruğunda bir kaynak kaydının var olan bir CI'a bağlanması da aynı güçlü anahtar kuralına uyar (Q2,
ADR-0111): hedef CI'ı bugün bildiren öteki kaynak kayıtlarının seri ya da UUID'si kayıttakiyle hiç kesişmiyorsa
bunlar iki ayrı nesnedir (``link_blockers``).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .governance import retired_sql
from .identity.keys import extract_keys
from .identity.model import SourceRecord
from .staleness import RETIRED_VALUES

#: Çelişkisi iki ayrı nesne anlamına gelen güçlü kimlik anahtarları (kural 7: ad tek başına kimlik değildir)
CONFLICT_KEYS: dict[str, str] = {"serial": "Seri numaraları", "uuid": "UUID'ler"}

#: Mükerrerden ana CI'a aktarılmayan elle değerler: yaşam döngüsü (mükerrer emekliye ayrılır), sahiplik onayı (onay
#: kişiye ve CI'a özgüdür) ve sistem alanları
NOT_CARRIED = frozenset(RETIRED_VALUES) | frozenset({
    "attestation_status", "attested", "attested_by", "attested_date", "duplicate_of", "discovery_source",
    "first_discovered", "last_discovered", "sys_class_name", "name"})

#: Ana CI önerisinin ölçütleri, sırasıyla (ServiceNow'un önerdikleri ve Evren'e özgü ilk ölçüt)
CRITERIA_TR = (
    ("servicenow", "ServiceNow'da kaydı olan CI (olay, değişiklik ve talepler bu sys_id'yi gösterir)"),
    ("relations", "En çok ilişkisi olan CI"),
    ("oldest", "En eski oluşturulan CI"),
    ("first", "Ölçütler eşit; ilk CI"),
)


@dataclass(frozen=True)
class MergeSide:
    """Birleştirmenin bir tarafı: kararı etkileyen bilgiler (API ve uzlaştırıcı aynı alanları doldurur)."""

    sys_id: str
    sys_class_name: str
    family: str = ""
    name: str | None = None
    duplicate_of: str | None = None
    retired: bool = False
    strong_keys: Mapping[str, frozenset[str]] = field(default_factory=dict)
    relations: int = 0
    created: datetime | None = None
    in_servicenow: bool = False
    #: CI'ın müşterisi (T1.3, ADR-0102): müşteri bayraklı kanonik şirketin sys_id'si ve adı; yoksa sağlayıcının
    customer: str | None = None
    customer_name: str | None = None


#: Birleştirmenin taraflarını okuyan sorgu (API ve uzlaştırıcı ortak; parametre: sys_id dizisi). Tür ve güçlü
#: anahtarlar kimlik profilinden (kimlik motorunun gördüğü), "ServiceNow'da" ilk yükleme bağından veya replika
#: eşlemesinden. Sorguya giren tek parça sabit emeklilik koşuludur (retired_sql); değerler parametredir.
SIDE_SQL = f"""
SELECT c.sys_id, c.sys_class_name, c.name, c.duplicate_of, {retired_sql('c')} AS retired, c.sys_created_on,
       coalesce(p.family, '') AS family, coalesce(p.keys, '{{}}'::jsonb) AS keys,
       (SELECT count(*) FROM cmdb.cmdb_rel_ci r WHERE r.parent = c.sys_id OR r.child = c.sys_id) AS relations,
       (EXISTS (SELECT 1 FROM ingest.identity_link l WHERE l.ci_sys_id = c.sys_id AND l.active AND l.method = 'import')
        OR EXISTS (SELECT 1 FROM sync.sn_ci_map m WHERE m.evren_sys_id = c.sys_id AND m.sn_sys_id IS NOT NULL))
         AS in_servicenow,
       cust.sys_id::text AS customer, cust.name AS customer_name
  FROM cmdb.cmdb_ci c LEFT JOIN ingest.identity_profile p ON p.ci_sys_id = c.sys_id
  LEFT JOIN LATERAL (SELECT k.sys_id, k.name FROM ref.core_company cc
                       JOIN ref.core_company k ON k.sys_id = coalesce(cc.canonical, cc.sys_id)
                      WHERE cc.sys_id = c.company AND k.customer) cust ON true
 WHERE c.sys_id = ANY(%s::bpchar[])"""  # noqa: S608  # nosec B608


def side_from_row(row: Mapping[str, Any]) -> MergeSide:
    """``SIDE_SQL`` satırından birleştirme tarafı."""
    keys = row.get("keys") or {}
    return MergeSide(
        sys_id=row["sys_id"], sys_class_name=row["sys_class_name"], family=row.get("family") or "", name=row.get("name"),
        duplicate_of=row.get("duplicate_of"), retired=bool(row.get("retired")),
        strong_keys={"serial": frozenset(keys.get("serials") or ()), "uuid": frozenset(keys.get("uuids") or ())},
        relations=int(row.get("relations") or 0), created=row.get("sys_created_on"),
        in_servicenow=bool(row.get("in_servicenow")), customer=row.get("customer"),
        customer_name=row.get("customer_name"))


@dataclass(frozen=True)
class Blocker:
    code: str
    message: str

    def as_json(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


def _label(side: MergeSide) -> str:
    return side.name or side.sys_id


def blockers(main: MergeSide, dup: MergeSide) -> list[Blocker]:
    """Birleştirmeyi engelleyen durumlar (boş liste: birleştirilebilir). Sıra ekranda gösterilen sıradır."""
    out: list[Blocker] = []
    if main.sys_id == dup.sys_id:
        return [Blocker("ayni_ci", "Bir CI kendisiyle birleştirilemez.")]
    if dup.duplicate_of:
        out.append(Blocker("zaten_birlestirildi", f"{_label(dup)} zaten başka bir CI ile birleştirilmiş."))
    if main.duplicate_of:
        out.append(Blocker("ana_ci_mukerrer", f"{_label(main)} başka bir CI'ın mükerreri olarak birleştirilmiş; "
                                              "ana CI olamaz."))
    if main.retired:
        out.append(Blocker("ana_ci_emekli", f"{_label(main)} emekliye ayrılmış; emekli bir CI ana CI olamaz."))
    if main.family and dup.family and main.family != dup.family:
        out.append(Blocker("tur_farkli", "İki CI farklı türde (ör. fiziksel sunucu ile sanal makine); aynı nesne "
                                         "olamazlar."))
    if main.customer and dup.customer and main.customer != dup.customer:
        # Müşteri kapsamı (T1.3, ADR-0102): iki müşterinin verisi hiçbir koşulda tek kayda birleşmez
        out.append(Blocker("musteri_farkli",
                           f"İki CI farklı müşterilerin ({main.customer_name or main.customer} / "
                           f"{dup.customer_name or dup.customer}); iki müşterinin verisi tek kayda birleştirilmez. "
                           "Yanlış müşteride görünen CI'ın şirketini ya da kaynak örneğinin müşterisini düzeltin."))
    for key, label in CONFLICT_KEYS.items():
        a, b = main.strong_keys.get(key) or frozenset(), dup.strong_keys.get(key) or frozenset()
        if a and b and not a & b:
            out.append(Blocker(f"{key}_celiski",
                               f"{label} farklı ({', '.join(sorted(a))} / {', '.join(sorted(b))}): bunlar iki ayrı "
                               "nesne. Yanlış bağlanmış bir kaynak kaydı varsa önce onu Ayır… ile ayırın."))
    return out


#: Kuyruk kararında hedef CI'ı bugün bildiren öteki kaynak kayıtları (Q2). Seri ve UUID bu kayıtların kendi
#: değerlerinden çıkarılır: kimlik profili geçmişte görülen her değeri taşır, askıdaki bağın eski değeri de orada kalır.
#: Parametreler: hedef CI, kaydın kaynağı, kaydın anahtarı (kayıt kendisiyle karşılaştırılmaz).
LINKED_RECORDS_SQL = """
SELECT sr.data_source, sr.source_key, sr.class_hint, sr.attributes, sr.lookup, sr.external_ids
  FROM ingest.identity_link l JOIN ingest.source_record sr USING (data_source, source_key)
 WHERE l.ci_sys_id = %s AND l.active AND NOT (l.data_source = %s AND l.source_key = %s)
   AND sr.status IN ('active', 'missing')
 ORDER BY sr.data_source, sr.source_key"""


def strong_keys_of(row: Mapping[str, Any]) -> dict[str, frozenset[str]]:
    """Kaynak kaydı satırının güçlü kimlik anahtarları (seri, UUID), kimlik motorunun normalleştirmesiyle."""
    keys = extract_keys(SourceRecord(
        data_source=str(row.get("data_source") or ""), source_key=str(row.get("source_key") or ""),
        class_hint=str(row.get("class_hint") or "cmdb_ci"), attributes=row.get("attributes") or {},
        lookup=row.get("lookup") or {}, external_ids=row.get("external_ids") or {}))
    return {"serial": keys.serials, "uuid": keys.uuids}


def link_blockers(record: Mapping[str, frozenset[str]],
                  others: Sequence[tuple[str, Mapping[str, frozenset[str]]]]) -> list[Blocker]:
    """Kaydın hedef CI'a bağlanmasını engelleyen güçlü anahtar çelişkileri (boş liste: bağlanabilir).

    ``others``: hedef CI'ın öteki etkin kaynak kayıtları (kaynak adı, anahtarlar). Bir anahtar türünde kayıt da öteki
    kayıtlar da değer taşıyor ve hiç ortak değer yoksa engeldir; tek taraflı değer çelişki değildir (dedup ile aynı)."""
    out: list[Blocker] = []
    for key, label in CONFLICT_KEYS.items():
        mine = record.get(key) or frozenset()
        theirs: dict[str, set[str]] = {}
        for source, keys in others:
            if keys.get(key):
                theirs.setdefault(source, set()).update(keys[key])
        every = frozenset().union(*theirs.values()) if theirs else frozenset()
        if mine and every and not mine & every:
            said = "; ".join(f"{s}: {', '.join(sorted(v))}" for s, v in sorted(theirs.items()))
            out.append(Blocker(f"{key}_celiski",
                               f"{label} farklı: bu kayıt {', '.join(sorted(mine))}, hedef CI'ın öteki kaynakları "
                               f"{said}. Bunlar iki ayrı nesne. Yeni CI açın ya da kaynakta düzeltilecek olarak "
                               "işaretleyin; öteki kaynak yeni değeri bildirince yeniden deneyin."))
    return out


def recommend_main(a: MergeSide, b: MergeSide) -> tuple[MergeSide, str, str]:
    """Ana CI önerisi: (önerilen taraf, ölçüt kodu, Türkçe gerekçe). Karar insanındır; öneri değiştirilebilir."""
    labels = dict(CRITERIA_TR)
    if a.in_servicenow != b.in_servicenow:
        return (a if a.in_servicenow else b), "servicenow", labels["servicenow"]
    if a.relations != b.relations:
        return (a if a.relations > b.relations else b), "relations", labels["relations"]
    if a.created and b.created and a.created != b.created:
        return (a if a.created < b.created else b), "oldest", labels["oldest"]
    return (a if a.sys_id <= b.sys_id else b), "first", labels["first"]


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def manual_carry(dup_manual: Mapping[str, Any], main_values: Mapping[str, Any]) -> dict[str, Any]:
    """Mükerrerde elle girilmiş, ana CI'da boş olan değerler (ana CI'ın Manual kaydına aktarılır).

    ``main_values``: ana CI'ın bugünkü golden record değerleri (sütunlar ve sınıf öznitelikleri birlikte)."""
    return {k: v for k, v in sorted(dup_manual.items())
            if k not in NOT_CARRIED and not _empty(v) and _empty(main_values.get(k))}


def manual_kept(dup_manual: Mapping[str, Any], main_values: Mapping[str, Any]) -> list[str]:
    """Mükerrerde elle girilmiş ama ana CI'da başka değeri olan alanlar: ana CI'ın değeri kalır (önizlemede gösterilir)."""
    return sorted(k for k, v in dup_manual.items()
                  if k not in NOT_CARRIED and not _empty(v) and not _empty(main_values.get(k))
                  and main_values.get(k) != v)


def prior_lifecycle(dup_manual: Mapping[str, Any]) -> dict[str, Any]:
    """Mükerrer emekliye ayrılmadan önce Manual kaydındaki yaşam döngüsü değerleri (yoksa None; geri almada kullanılır)."""
    return {k: dup_manual.get(k) for k in RETIRED_VALUES}


def restore_lifecycle(manual: Mapping[str, Any], prior: Mapping[str, Any]) -> dict[str, Any]:
    """Geri almada mükerrerin Manual kaydı: yaşam döngüsü değerleri birleştirmeden önceki hâline döner (önceden
    yoksa alan kaldırılır). Birleştirmeden sonra yaşam döngüsü elle değiştirildiyse dokunulmaz."""
    out = dict(manual)
    for key, retired in RETIRED_VALUES.items():
        if out.get(key) != retired:
            continue  # birleştirmeden sonra başka bir karar yazılmış
        if prior.get(key) is None:
            out.pop(key, None)
        else:
            out[key] = prior[key]
    return out


def summary_tr(*, main: str, duplicate: str, links: int, relations: int, dependents: int, carried: int,
               records: int = 0) -> str:
    """Uygulanan birleştirmenin tek cümlelik özeti (istek sonucu ve CI geçmişi)."""
    parts = [f"{links} kaynak kaydı {main} CI'ına taşındı"]
    if records:
        parts.append(f"{records} açık süreç kaydı ana CI'a bağlandı")
    if relations:
        parts.append(f"{relations} ilişki yeniden bağlandı")
    if dependents:
        parts.append(f"{dependents} bağımlı kayıt taşındı")
    if carried:
        parts.append(f"{carried} elle girilmiş değer aktarıldı")
    return "; ".join(parts) + f"; {duplicate} emekliye ayrıldı ve mükerrer olarak işaretlendi."
