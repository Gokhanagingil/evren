"""Veri akışı (R1.5, ADR-0110): kaynaktan gelen kaydın akıl katmanından geçtikten sonra nereye vardığı.

Saklanmaz; bugünkü durumdan okunur: kaynak kaydı (``ingest.source_record``), kimlik bağı (``ingest.identity_link``),
eşleştirme kuyruğu, CMDB'ye alma politikası, kayıt istisnası ve uzlaştırma durumu (``cmdb.ci_reconciliation_state``).

Dört sonuç vardır ve her kayıt yalnız birine düşer:

* ``cmdb``: CMDB'de. Kayıt bir CI'a bağlı; yeni CI açmış ya da var olan CI'a bağlanmış olabilir.
* ``waiting``: Bekliyor. Eşleştirme kararı bekliyor ya da uzlaştırıcı henüz işlemedi.
* ``not_admitted``: Alınmadı. CMDB'ye alma politikası, kayıt istisnası, gölgedeki kaynak ya da analistin "kaynakta
  düzeltilecek" kararı (Q1).
* ``gone``: Artık gelmiyor. Kaynak son tam çalışmada göndermedi ya da silindi dedi (CI'a bağlıysa CI yerinde kalır).

Kişi, grup, konum ve değişiklik kayıtları CI değildir; bu görünüme girmez (Ana veriler).
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

OUTCOMES: dict[str, str] = {
    "cmdb": "CMDB'de",
    "waiting": "Bekliyor",
    "not_admitted": "Alınmadı",
    "gone": "Artık gelmiyor",
}

OUTCOME_HELP: dict[str, str] = {
    "cmdb": "Akıl katmanından geçti ve bir CI'a bağlandı.",
    "waiting": "Eşleştirme kararı bekliyor ya da henüz işlenmedi.",
    "not_admitted": "Kural ya da analist kararı gereği CMDB'ye alınmadı; kayıt saklanır.",
    "gone": "Kaynak artık göndermiyor.",
}

# Kayıt başına tek sonuç: önce "artık gelmiyor", sonra CI bağı, sonra alınmama nedenleri, kalan her şey bekliyor.
# ``sr`` takma adıyla ``ingest.source_record`` üzerinde kullanılır; parametre almaz.
OUTCOME_SQL = """CASE
    WHEN sr.status IN ('missing', 'deleted') THEN 'gone'
    WHEN EXISTS (SELECT 1 FROM ingest.identity_link l
                  WHERE l.data_source = sr.data_source AND l.source_key = sr.source_key AND l.active) THEN 'cmdb'
    WHEN EXISTS (SELECT 1 FROM ingest.admission_hold h
                  WHERE h.data_source = sr.data_source AND h.source_key = sr.source_key) THEN 'not_admitted'
    WHEN EXISTS (SELECT 1 FROM ingest.rule_exception e
                  WHERE e.kind = 'ignore_record' AND e.data_source = sr.data_source AND e.source_key = sr.source_key
                    AND e.status = 'active' AND e.valid_until > now()) THEN 'not_admitted'
    WHEN EXISTS (SELECT 1 FROM ingest.match_candidate m
                  WHERE m.data_source = sr.data_source AND m.source_key = sr.source_key AND m.status = 'open'
                    AND m.kind IN ('unmatched_shadow', 'unmatched_retiring')) THEN 'not_admitted'
    WHEN EXISTS (SELECT 1 FROM ingest.match_candidate m
                  WHERE m.data_source = sr.data_source AND m.source_key = sr.source_key
                    AND m.decision = 'fix_at_source')
     AND NOT EXISTS (SELECT 1 FROM ingest.match_candidate m
                      WHERE m.data_source = sr.data_source AND m.source_key = sr.source_key AND m.status = 'open')
      THEN 'not_admitted'
    ELSE 'waiting' END"""

# Yeni CI açan bağlar (uzlaştırıcının rule_ref değerleri; store._attach çağrıları)
NEW_CI_RULES = frozenset({"yeni CI", "yeni bağımlı CI", "elle oluşturma", "karar:new_ci"})

QUEUE_KIND = {
    "review": "Eşleştirme kararı bekliyor",
    "insufficient": "Kimlik bilgisi eksik; karar bekliyor",
    "unmatched_shadow": "Kaynak gölgede: yeni CI açamaz",
    "unmatched_retiring": "Kaynak devrediliyor: yeni CI açamaz",
}


def created_ci(method: str, rule_ref: str | None, source_key: str, ci_sys_id: str) -> bool:
    """Bu bağ CI'ı açan bağ mı? İlk yükleme CI'ı kaynağın sys_id'siyle açar."""
    if (rule_ref or "") in NEW_CI_RULES:
        return True
    return method == "import" and source_key == ci_sys_id


def link_sentence(method: str, rule_ref: str | None, probability: float | None, created: bool) -> str:
    """Kimlik bağının tek cümlelik açıklaması."""
    rule = rule_ref or ""
    if method == "import":
        return ("İlk yükleme: kaynaktaki sys_id ile yeni CI açtı." if created
                else "İlk yükleme: aynı sys_id'li CI'a bağlandı.")
    if rule == "yeni bağımlı CI":
        return "Ana CI'ın altında yeni bağımlı CI açtı."
    if rule == "yeni CI":
        return "Eşleşen CI yoktu; yeni CI açtı."
    if rule == "elle oluşturma":
        return "Arayüzden elle oluşturuldu."
    if rule == "karar:new_ci":
        return "Analist kararıyla yeni CI açtı."
    if rule == "karar:merge":
        return "Analist kararıyla var olan CI'a bağlandı."
    if method == "split" or rule.startswith("ayırma:"):
        return "Birleştirme ayrıldı; kayıt bu CI'a taşındı."
    if method == "manual":
        return "Elle var olan CI'a bağlandı."
    if method == "score":
        pct = f" (%{round(probability * 100)})" if probability is not None else ""
        return f"Olasılık puanıyla var olan CI'a bağlandı{pct}."
    if rule.startswith("öncelik"):
        return f"Kimlik kuralıyla var olan CI'a bağlandı ({rule})."
    return "Var olan CI'a bağlandı."


ATTRIBUTE_STATUS: dict[str, str] = {
    "used": "Kullanıldı",
    "same": "Aynı değer",
    "other": "Başka kaynak kullanıldı",
    "shadow": "Gölge: yazılmadı",
    "blocked": "Bu kaynak yazamaz",
    "dropped": "Geçersiz değer",
    "unused": "Kullanılmadı",
}


def _pairs(value: Any) -> list[tuple[str, Any]]:
    out = []
    for item in value or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            out.append((str(item[0]), item[1]))
    return out


def attribute_status(attribute: str, data_source: str, winners: Mapping[str, Any],
                     conflicts: Mapping[str, Any]) -> tuple[str, str]:
    """Kaynağın bu özniteliğe verdiği değerin uzlaştırmadaki sonucu: (durum, açıklama)."""
    dropped = (conflicts.get("_dropped") or {}).get(attribute)
    if isinstance(dropped, Mapping) and dropped.get("source") == data_source:
        return "dropped", str(dropped.get("reason") or "Sözlüğe uymuyor")
    w = winners.get(attribute)
    if not isinstance(w, Mapping):
        return "unused", "Bu öznitelik için uzlaştırma kararı yok."
    winner, reason = str(w.get("source") or ""), str(w.get("reason") or "")
    if winner == data_source:
        return "used", reason
    if data_source in [s for s, _ in _pairs(w.get("shadow"))]:
        return "shadow", "Kaynak gölgede; değeri yalnız karşılaştırılır."
    blocked = w.get("unauthorized") or []
    if data_source in [b if isinstance(b, str) else (b[0] if b else "") for b in blocked]:
        return "blocked", f"Bu kaynağın rolü bu alanı yazamaz; {winner} değeri korunur."
    if data_source in [s for s, _ in _pairs(w.get("overridden"))]:
        return "other", f"{winner} kullanıldı. {reason}".strip()
    return "same", f"Değer aynı; {winner} kaydı esas alındı."


def attribute_rows(attributes: Mapping[str, Any], data_source: str, fields: Mapping[str, Mapping[str, Any]],
                   winners: Mapping[str, Any], conflicts: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Kaynağın gönderdiği ve sınıfta karşılığı olan her öznitelik için satır (ad sırasıyla)."""
    rows = []
    for name in sorted(attributes):
        if name not in fields:
            continue
        status, note = attribute_status(name, data_source, winners, conflicts)
        w = winners.get(name) if isinstance(winners.get(name), Mapping) else None
        rows.append({"attribute": name, "label": fields[name].get("label_tr") or name, "status": status,
                     "status_label": ATTRIBUTE_STATUS[status], "note": note,
                     "winner": (w or {}).get("source")})
    return rows


def summary_sentence(counts: Mapping[str, int]) -> str:
    """Kaynak başına tek cümle: bugün gelen kaydın kaçı CMDB'de, kaçı bekliyor, kaçı alınmadı."""
    received = sum(counts.get(k, 0) for k in ("cmdb", "waiting", "not_admitted"))
    if not received:
        return "Bugün gelen kayıt yok."
    parts = [f"{received} kaydın {counts.get('cmdb', 0)} tanesi CMDB'de"]
    if counts.get("waiting"):
        parts.append(f"{counts['waiting']} tanesi bekliyor")
    if counts.get("not_admitted"):
        parts.append(f"{counts['not_admitted']} tanesi alınmadı")
    return ", ".join(parts) + "."
