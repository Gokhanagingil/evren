"""CSV ile toplu CI içe aktarma (U6.3, ADR-0026 §6): ayrıştırma, başlık eşleme, satır doğrulama. Hiçbir şey yazmaz.

* Ayraç başlık satırından bulunur (virgül, noktalı virgül, sekme); UTF-8, BOM'lu olabilir; en çok 5000 satır.
* Başlık alan adı (``serial_number``) veya sözlükteki Türkçe etiket (``Seri numarası``) olabilir; ``sys_class_name``
  sütunu varsa satırın sınıfıdır, yoksa seçilen sınıf. Tanınmayan sütun yok sayılır ve önizlemede gösterilir.
* Hücreler elle düzenlemeyle aynı politikayla doğrulanır (``EditPolicy``). Evet/hayır, seçim listesinin Türkçe etiketi
  ve referansın adı (destek grubu "Linux Sistem Ekibi") değerine çevrilir; ad birden çok kayda uyarsa satır hatalıdır.
* Formül enjeksiyonu: ``=``, ``+``, ``@`` ile veya sekme/satır başıyla başlayan hücre reddedilir (değer sonradan bir
  elektronik tabloya aktarılırsa çalıştırılmasın).
"""
from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg import sql

from evren_core.metadata import Metadata

from .authz import Grant
from .editing import EditPolicy
from .errors import ApiError
from .present import REF_TABLES

__all__ = ["MAX_CHARS", "MAX_ROWS", "MAX_UPDATE_ROWS", "Column", "ImportPreview", "Row", "UpdatePreview",
           "UpdateRow", "parse_import", "parse_update"]

MAX_ROWS = 5000
MAX_CHARS = 2_000_000
FORMULA_START = ("=", "+", "@", "\t", "\r")
TRUE = {"true", "1", "evet", "e", "yes", "y", "doğru"}
FALSE = {"false", "0", "hayır", "h", "no", "n", "yanlış"}
DELIMITERS = {",": "virgül", ";": "noktalı virgül", "\t": "sekme"}
_SYSID = re.compile(r"^[0-9a-f]{32}$")


def _fold(text: str) -> str:
    """Türkçe büyük/küçük harf duyarsız karşılaştırma (İ → i, I → ı)."""
    return text.replace("İ", "i").replace("I", "ı").casefold().strip()


@dataclass
class Column:
    index: int
    header: str
    field: str | None
    label: str
    status: str  # ok | class | unknown | duplicate

    def as_json(self) -> dict[str, Any]:
        messages = {"ok": "", "class": "Satırın sınıfı", "unknown": "Tanınmadı; yok sayılır",
                    "duplicate": "Aynı alana ikinci sütun; yok sayılır"}
        return {"index": self.index, "header": self.header, "field": self.field, "label": self.label,
                "status": self.status, "message": messages[self.status]}


@dataclass
class Row:
    row_no: int
    cls: str
    name: str
    values: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def as_json(self) -> dict[str, Any]:
        return {"row_no": self.row_no, "class": self.cls, "name": self.name, "valid": not self.errors,
                "errors": self.errors, "attributes": sorted(self.values)}


@dataclass
class ImportPreview:
    delimiter: str
    columns: list[Column]
    rows: list[Row]

    @property
    def valid(self) -> list[Row]:
        return [r for r in self.rows if not r.errors]

    def as_json(self, *, limit: int = 500) -> dict[str, Any]:
        invalid = [r for r in self.rows if r.errors]
        shown = (invalid + self.valid)[:limit]
        return {"delimiter": DELIMITERS[self.delimiter], "columns": [c.as_json() for c in self.columns],
                "total": len(self.rows), "valid_count": len(self.valid), "invalid_count": len(invalid),
                "rows": [r.as_json() for r in sorted(shown, key=lambda r: r.row_no)]}


def _delimiter(first_line: str) -> str:
    counts = {d: first_line.count(d) for d in DELIMITERS}
    best = max(counts, key=lambda d: (counts[d], d == ","))
    return best if counts[best] else ","


def _map_columns(md: Metadata, headers: list[str], default_cls: str) -> list[Column]:
    all_fields = {f["name"] for c in md.classes for f in c.get("fields") or []}
    by_label: dict[str, str] = {}
    for name, f in md.fields_of(default_cls).items():
        by_label.setdefault(_fold(str(f.get("label_tr", ""))), name)
    for c in md.classes:
        for f in c.get("fields") or []:
            by_label.setdefault(_fold(str(f.get("label_tr", ""))), f["name"])
    labels = {n: str(f.get("label_tr", n)) for n, f in md.fields_of(default_cls).items()}
    cols: list[Column] = []
    used: set[str] = set()
    for i, raw in enumerate(headers):
        header = raw.strip()
        key = header.lower()
        if key in ("sys_class_name", "sınıf", "sinif"):
            status, name = ("class" if "sys_class_name" not in used else "duplicate"), "sys_class_name"
        else:
            name = key if key in all_fields else by_label.get(_fold(header))
            status = "unknown" if name is None else ("duplicate" if name in used else "ok")
        if name and status in ("ok", "class"):
            used.add(name)
        cols.append(Column(i, header[:120], name if status in ("ok", "class") else None,
                           labels.get(name or "", "Sınıf" if name == "sys_class_name" else (name or "")), status))
    return cols


def _resolve_ref(conn: psycopg.Connection[Any], table: str, value: str) -> str:
    if _SYSID.match(value):
        return value
    if table not in REF_TABLES:
        raise ValueError("Başvuru sys_id olmalı")
    extra = sql.SQL(" OR lower(user_name) = lower(%s)") if table == "sys_user" else sql.SQL("")
    params = (value, value) if table == "sys_user" else (value,)
    rows = conn.execute(sql.SQL("SELECT sys_id FROM {} WHERE lower(name) = lower(%s){} LIMIT 2").format(
        sql.Identifier("ref", table), extra), params).fetchall()
    if not rows:
        raise ValueError(f"'{value[:60]}' bulunamadı")
    if len(rows) > 1:
        raise ValueError(f"'{value[:60]}' birden çok kayda uyuyor; sys_id yazın")
    return str(rows[0][0])


def _pre_coerce(conn: psycopg.Connection[Any], policy: EditPolicy, cls: str, name: str, value: str) -> Any:
    """CSV metnini EditPolicy'nin beklediği türe çevirir (evet/hayır, seçim etiketi, referans adı)."""
    spec = policy._all(cls).get(name)
    if spec is None:
        return value  # EditPolicy anlamlı hata verir
    if spec.choices is not None:
        if value in spec.choices:
            return value
        for key, label in spec.choices.items():
            if _fold(label) == _fold(value):
                return key
        return value
    if spec.type == "boolean":
        folded = _fold(value)
        if folded in TRUE:
            return True
        if folded in FALSE:
            return False
        raise ValueError("Evet/hayır bekleniyor")
    if spec.type == "reference":
        return _resolve_ref(conn, spec.reference or "", value)
    return value


def parse_import(conn: psycopg.Connection[Any], md: Metadata, policy: EditPolicy, text: str, default_cls: str,
                 grant_for: Callable[[str], Grant]) -> ImportPreview:
    """CSV'yi ayrıştırır ve her satırı doğrular. Biçim hatası (boş dosya, çok satır) ``ApiError``; satır hatası satırda."""
    if len(text) > MAX_CHARS:
        raise ApiError(413, "dosya_cok_buyuk", f"Dosya en çok {MAX_CHARS // 1_000_000} MB olabilir.")
    text = text.lstrip("﻿")
    if not text.strip():
        raise ApiError(422, "bos_dosya", "Dosya boş.")
    delimiter = _delimiter(text.splitlines()[0])
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True))
    except csv.Error:
        raise ApiError(422, "csv_bozuk", "CSV ayrıştırılamadı (tırnak işaretlerini denetleyin).") from None
    header, body = rows[0], [r for r in rows[1:] if any(c.strip() for c in r)]
    if len(body) > MAX_ROWS:
        raise ApiError(422, "cok_satir", f"Tek dosyada en çok {MAX_ROWS} satır içe aktarılabilir.")
    if not body:
        raise ApiError(422, "satir_yok", "Başlık dışında satır yok.")
    columns = _map_columns(md, header, default_cls)
    if not any(c.field == "name" for c in columns):
        raise ApiError(422, "ad_sutunu_yok", "Ad sütunu (name veya 'Ad') zorunludur.")
    cls_col = next((c for c in columns if c.status == "class"), None)
    out: list[Row] = []
    grants: dict[str, Grant] = {}
    for n, cells in enumerate(body, start=1):
        cls = (cells[cls_col.index].strip() if cls_col and cls_col.index < len(cells) else "") or default_cls
        row = Row(n, cls[:80], "")
        if cls not in md.hierarchy or cls == "cmdb_ci":
            row.errors.append("Sınıf tanımsız veya kök sınıf")
            out.append(row)
            continue
        if cls not in grants:
            grants[cls] = grant_for(cls)
        if not grants[cls].allowed:
            row.errors.append("Bu sınıfta CI açma izniniz yok")
            out.append(row)
            continue
        raw: dict[str, Any] = {}
        for col in columns:
            if col.status != "ok" or col.index >= len(cells):
                continue
            value = cells[col.index].strip()
            if not value:
                continue
            if cells[col.index].startswith(FORMULA_START) or value.startswith(FORMULA_START):
                row.errors.append(f"{col.label or col.header}: formül olabilecek değer (=, +, @ ile başlıyor) kabul "
                                  "edilmez")
                continue
            try:
                raw[col.field] = _pre_coerce(conn, policy, cls, col.field or "", value)  # type: ignore[index]
            except ValueError as exc:
                row.errors.append(f"{col.label or col.header}: {exc}")
        row.name = str(raw.get("name") or "")[:255]
        if not row.name:
            row.errors.append("Ad boş")
        if not row.errors:
            try:
                row.values = {k: v for k, v in policy.validate(conn, cls, grants[cls], raw).items() if v is not None}
            except ApiError as exc:
                labels = {c.field: c.label or c.header for c in columns if c.field}
                row.errors += [f"{labels.get(d.get('alan'), d.get('alan'))}: {d.get('hata')}" for d in exc.details] \
                    or [exc.message]
        out.append(row)
    return ImportPreview(delimiter, columns, out)


# ---------------------------------------------------------------------------------------------- toplu güncelleme
#: Toplu güncellemede bir dosyada en çok satır (toplu değişiklik freni; daha büyüğü parçalara bölünür)
MAX_UPDATE_ROWS = 2000


@dataclass
class UpdateRow:
    row_no: int
    sys_id: str
    name: str = ""
    cls: str = ""
    changes: list[dict[str, Any]] = field(default_factory=list)
    values: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def as_json(self) -> dict[str, Any]:
        state = "error" if self.errors else ("change" if self.values else "same")
        return {"row": self.row_no, "sys_id": self.sys_id, "name": self.name, "class": self.cls, "state": state,
                "changes": self.changes, "errors": self.errors}


@dataclass
class UpdatePreview:
    delimiter: str
    columns: list[Column]
    rows: list[UpdateRow]

    @property
    def valid(self) -> list[UpdateRow]:
        return [r for r in self.rows if not r.errors and r.values]

    def as_json(self) -> dict[str, Any]:
        counts = {"change": 0, "same": 0, "error": 0}
        for r in self.rows:
            counts[r.as_json()["state"]] += 1
        return {"delimiter": DELIMITERS[self.delimiter], "columns": [c.as_json() for c in self.columns],
                "rows": [r.as_json() for r in self.rows], "counts": counts, "total": len(self.rows),
                "max_rows": MAX_UPDATE_ROWS}


def _ref_names(conn: psycopg.Connection[Any], wanted: dict[str, set[str]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for table, ids in wanted.items():
        if table in REF_TABLES and ids:
            out.update(dict(conn.execute(sql.SQL("SELECT sys_id, name FROM {} WHERE sys_id = ANY(%s::bpchar[])").format(
                sql.Identifier("ref", table)), (sorted(ids),)).fetchall()))
    return out


def _shown(spec: Any, value: Any, refs: dict[str, str]) -> str:
    if value is None or value == "":
        return "boş"
    if spec is not None and spec.reference:
        return refs.get(str(value), str(value))
    if spec is not None and spec.choices:
        return spec.choices.get(str(value), str(value))
    if isinstance(value, bool):
        return "evet" if value else "hayır"
    return str(value)


def parse_update(conn: psycopg.Connection[Any], md: Metadata, policy: EditPolicy, text: str,
                 grant_for: Callable[[str, str, dict[str, Any] | None], Grant]) -> UpdatePreview:
    """Var olan CI'ların toplu güncellemesi (Z1.4b, ADR-0069): ``sys_id`` sütunu zorunlu, öteki sütunlar elle
    düzenlenebilen alanlar. Her satır tek CI düzenlemesiyle aynı yetki (koşullu yazma, değişiklikten sonra da) ve
    doğrulamadan geçer; boş hücre değişiklik değildir. Değişmeyen alan sete girmez. Hiçbir şey yazmaz."""
    if len(text) > MAX_CHARS:
        raise ApiError(413, "dosya_cok_buyuk", f"Dosya en çok {MAX_CHARS // 1_000_000} MB olabilir.")
    text = text.lstrip("﻿")
    if not text.strip():
        raise ApiError(422, "bos_dosya", "Dosya boş.")
    delimiter = _delimiter(text.splitlines()[0])
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True))
    except csv.Error:
        raise ApiError(422, "csv_bozuk", "CSV ayrıştırılamadı (tırnak işaretlerini denetleyin).") from None
    header, body = rows[0], [r for r in rows[1:] if any(c.strip() for c in r)]
    if len(body) > MAX_UPDATE_ROWS:
        raise ApiError(422, "cok_satir", f"Tek dosyada en çok {MAX_UPDATE_ROWS} satır güncellenebilir; dosyayı bölün.")
    if not body:
        raise ApiError(422, "satir_yok", "Başlık dışında satır yok.")
    id_col = next((i for i, h in enumerate(header) if h.strip().lower() == "sys_id"), None)
    if id_col is None:
        raise ApiError(422, "sys_id_sutunu_yok", "sys_id sütunu zorunludur (güncellenecek CI'ın kimliği).")
    columns = _map_columns(md, header, "cmdb_ci")
    for c in columns:
        if c.index == id_col:
            c.field, c.label, c.status = "sys_id", "sys_id", "class"  # kimlik sütunu: değer değil
        elif c.status == "class":
            c.field, c.status = None, "unknown"  # sınıf toplu güncellemeyle değişmez
    fields = [c for c in columns if c.status == "ok"]
    if not fields:
        raise ApiError(422, "alan_sutunu_yok", "sys_id dışında en az bir alan sütunu gerekli.")
    ids = [(cells[id_col].strip().lower() if id_col < len(cells) else "") for cells in body]
    found = {sid: (cls, name, doc) for sid, cls, name, doc in conn.execute(
        "SELECT sys_id, sys_class_name, name, to_jsonb(c) FROM cmdb.cmdb_ci c WHERE sys_id = ANY(%s::bpchar[])",
        ([i for i in ids if _SYSID.match(i)],)).fetchall()}
    seen: set[str] = set()
    out: list[UpdateRow] = []
    pending_refs: dict[str, set[str]] = {}
    for n, (cells, sid) in enumerate(zip(body, ids, strict=True), start=1):
        row = UpdateRow(n, sid)
        if not _SYSID.match(sid):
            row.errors.append("sys_id 32 haneli küçük harf onaltılık olmalı")
            out.append(row)
            continue
        if sid in seen:
            row.errors.append("Aynı CI dosyada ikinci kez geçiyor")
            out.append(row)
            continue
        seen.add(sid)
        if sid not in found:
            row.errors.append("CI bulunamadı")
            out.append(row)
            continue
        cls, name, doc = found[sid]
        row.cls, row.name = cls, name or "(adsız)"
        grant = grant_for(cls, sid, None)
        if not grant.allowed:
            row.errors.append("Bu CI'ı düzenleme izniniz yok")
            out.append(row)
            continue
        raw: dict[str, Any] = {}
        for col in fields:
            if col.index >= len(cells) or not cells[col.index].strip():
                continue
            value = cells[col.index].strip()
            if cells[col.index].startswith(FORMULA_START) or value.startswith(FORMULA_START):
                row.errors.append(f"{col.label or col.header}: formül olabilecek değer (=, +, @ ile başlıyor) kabul "
                                  "edilmez")
                continue
            try:
                raw[col.field] = _pre_coerce(conn, policy, cls, col.field or "", value)  # type: ignore[index]
            except ValueError as exc:
                row.errors.append(f"{col.label or col.header}: {exc}")
        if row.errors or not raw:
            out.append(row)
            continue
        try:
            values = policy.validate(conn, cls, grant, raw)
        except ApiError as exc:
            labels = {c.field: c.label or c.header for c in columns if c.field}
            row.errors += [f"{labels.get(d.get('alan'), d.get('alan'))}: {d.get('hata')}" for d in exc.details] \
                or [exc.message]
            out.append(row)
            continue
        specs = policy._all(cls)
        current = {k: (doc.get(k) if k in doc else (doc.get("class_attributes") or {}).get(k)) for k in values}
        changed = {k: v for k, v in values.items()
                   if str(v if v is not None else "") != str(current[k] if current[k] is not None else "")
                   and not (isinstance(v, int | float) and current[k] is not None and _same_number(v, current[k]))}
        if changed and not grant_for(cls, sid, changed).allowed:
            row.errors.append("Değişiklikten sonra CI yetkinizin dışında kalır (koşullu yazma)")
            out.append(row)
            continue
        row.values = changed
        for k in changed:
            spec = specs.get(k)
            if spec is not None and spec.reference:
                pending_refs.setdefault(spec.reference, set()).update(
                    str(x) for x in (current[k], changed[k]) if x)
        out.append(row)
    refs = _ref_names(conn, pending_refs)
    for row in out:
        specs = policy._all(row.cls) if row.cls else {}
        doc = found.get(row.sys_id, (None, None, {}))[2]
        for k, v in row.values.items():
            spec = specs.get(k)
            before = doc.get(k) if k in doc else (doc.get("class_attributes") or {}).get(k)
            row.changes.append({"field": k, "label": spec.label if spec else k, "before": _shown(spec, before, refs),
                                "after": _shown(spec, v, refs)})
    return UpdatePreview(delimiter, columns, out)


def _same_number(a: Any, b: Any) -> bool:
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False
