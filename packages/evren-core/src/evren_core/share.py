"""Uygulamalar arası veri paylaşımı: ``share_v1`` (P2, ADR-0108).

Evren, GRC ve ITSM (ve sonraki uygulamalar) PostgreSQL Foreign Data Wrappers (postgres_fdw) ile bağlanır. Evren'in
tarafı yalnız üreticidir: tüketici uygulama Evren'in CI bilgisini salt okunur görür ve seçtiği CI'ın ``sys_id``'sini
kendi kaydına yazar. Sözleşme göç 0107'deki ``share_v1`` görünümleridir; bu modül:

* tüketicilerin **istenen durum** dosyasını doğrular (ad, açıklama, kök sınıflar, sağlayıcı ve müşteri kapsamı, emekli
  CI'lar, bağlantı sınırı) ve kapsamı Türkçe cümleye çevirir;
* istenen durumu veritabanına uygular: tüketici başına giriş rolü (parolasız; kurum sertifikasıyla bağlanır), okuyucu
  grubuna üyelik, ``meta.share_consumer`` kaydı; dosyadan çıkan tüketici kapatılır (giriş kapanır, satırlar anında
  kesilir). Uygulayan sahip rolüdür (``tools/share_consumers.py``); servislerin rol açma yetkisi yoktur;
* politikaya bağlı türetilmiş değerleri (işletim sisteminin katalog adı, destek sonu ve durumu) ``gov.ci_support``'a
  yazar. Hesap yaşam sonu ve normalleştirme modüllerinin kendisidir (aynı eşleme SQL'i, aynı ``Product.state``);
  görev çalışanı saatte bir ve politika değişince çağırır.

Kullanıcı kimliği FDW'den geçmez: satır süzgeci tüketici uygulama düzeyindedir. Son kullanıcıya göre süzme (ör. müşteri
portali) tüketicinin işidir; Evren her CI'da ``customer`` sütununu verir.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

SCHEMA = "share_v1"
CONTRACT_VERSION = "1.0"
READER_ROLE = "evren_share_reader"
ROLE_PREFIX = "evren_share_"
#: Sözleşmedeki görünümler (göç 0107). Yeni görünüm eklenirse burada, belgede (docs/19) ve sözleşme testinde.
VIEWS = ("ci", "ci_support", "ci_redirect", "ci_relation", "ci_class", "choice", "consumer", "contract")
#: Sözleşme sütunlarında izinli tipler: yalnız PostgreSQL'in yerleşik tipleri (tüketicide Evren'in alan tipleri yok).
ALLOWED_TYPES = frozenset({"text", "smallint", "integer", "bigint", "boolean", "date", "uuid", "text[]",
                           "timestamp with time zone", "numeric"})

_NAME = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
_SYSID = re.compile(r"^[0-9a-f]{32}$")
_KEYS = {"name", "description", "classes", "provider", "customers", "retired", "connection_limit"}
_STATE_ORDER = ("ended", "ending", "extended", "supported")


@dataclass(frozen=True)
class Consumer:
    """Bir tüketici uygulamanın istenen durumu. ``customers``: ``None`` bütün müşteriler, boş demet hiçbiri, aksi hâlde
    müşteri adları ya da sys_id'leri (uygulamada kanonik sys_id'ye çözülür)."""

    name: str
    description: str
    classes: tuple[str, ...] | None = None
    include_provider: bool = True
    customers: tuple[str, ...] | None = None
    include_retired: bool = True
    connection_limit: int = 10

    @property
    def role(self) -> str:
        return ROLE_PREFIX + self.name


def scope_text(classes: Sequence[str] | None, include_provider: bool, customers: Sequence[str] | None,
               include_retired: bool, customer_names: Mapping[str, str] | None = None) -> str:
    """Kapsamın Türkçe cümlesi (araç çıktısı, panel). ``customer_names``: sys_id → ad (varsa adla yazılır)."""
    cls = "bütün CI sınıfları" if not classes else ", ".join(classes) + " (alt sınıflarıyla)"
    names = customer_names or {}
    who = []
    if include_provider:
        who.append("sağlayıcının kendi CI'ları")
    if customers is None:
        who.append("bütün müşterilerin CI'ları")
    elif customers:
        shown = [names.get(c, c) for c in customers[:5]]
        more = f" ve {len(customers) - 5} müşteri daha" if len(customers) > 5 else ""
        who.append("şu müşterilerin CI'ları: " + ", ".join(shown) + more)
    return (f"{cls}; {' ve '.join(who) if who else 'hiçbir CI'}; "
            + ("emekli CI'lar dahil" if include_retired else "emekli CI'lar hariç") + ".")


def load_consumers(doc: Mapping[str, Any] | None, *, hierarchy: Any = None) -> tuple[list[Consumer], list[str]]:
    """İstenen durum dosyası (YAML'den okunmuş) → tüketiciler ve hatalar. ``hierarchy`` verilirse sınıflar sözlükte
    aranır. Dosya biçimi docs/19'dadır."""
    errs: list[str] = []
    if doc is None:
        return [], []
    if not isinstance(doc, Mapping) or set(doc) - {"consumers"}:
        return [], ["dosya yalnız 'consumers' listesini içermeli"]
    rows = doc.get("consumers") or []
    if not isinstance(rows, list):
        return [], ["consumers bir liste olmalı"]
    out: list[Consumer] = []
    seen: set[str] = set()
    for i, raw in enumerate(rows, 1):
        at = f"consumers[{i}]"
        if not isinstance(raw, Mapping):
            errs.append(f"{at}: her tüketici bir sözlük olmalı")
            continue
        extra = sorted(set(raw) - _KEYS)
        if extra:
            errs.append(f"{at}: bilinmeyen alan: {', '.join(extra)}")
        name = str(raw.get("name") or "")
        at = f"{at} ({name or '?'})"
        if not _NAME.match(name):
            errs.append(f"{at}: name küçük harf, rakam ve alt çizgi; harfle başlar, 2–31 karakter")
        elif name in seen:
            errs.append(f"{at}: aynı ad iki kez")
        seen.add(name)
        desc = str(raw.get("description") or "").strip()
        if not 3 <= len(desc) <= 300:
            errs.append(f"{at}: description 3–300 karakter olmalı (hangi uygulama, ne için)")
        classes = raw.get("classes")
        cls: tuple[str, ...] | None = None
        if classes is not None:
            if not isinstance(classes, list) or not classes or not all(isinstance(c, str) and c for c in classes):
                errs.append(f"{at}: classes boş olmayan bir sınıf adı listesi olmalı (yoksa bütün sınıflar)")
            else:
                cls = tuple(dict.fromkeys(classes))
                if len(cls) > 50:
                    errs.append(f"{at}: en çok 50 kök sınıf")
                if hierarchy is not None:
                    unknown = [c for c in cls if c not in hierarchy]
                    if unknown:
                        errs.append(f"{at}: sözlükte olmayan sınıf: {', '.join(unknown)}")
        bools = {}
        for key, default in (("provider", True), ("retired", True)):
            v = raw.get(key, default)
            if not isinstance(v, bool):
                errs.append(f"{at}: {key} true ya da false olmalı")
                v = default
            bools[key] = v
        cust_raw = raw.get("customers", "all")
        customers: tuple[str, ...] | None
        if cust_raw == "all":
            customers = None
        elif cust_raw == "none":
            customers = ()
        elif isinstance(cust_raw, list) and cust_raw and all(isinstance(c, str) and c.strip() for c in cust_raw):
            customers = tuple(dict.fromkeys(c.strip() for c in cust_raw))
            if len(customers) > 500:
                errs.append(f"{at}: en çok 500 müşteri")
        else:
            errs.append(f"{at}: customers 'all', 'none' ya da müşteri adı/sys_id listesi olmalı")
            customers = ()
        if not bools["provider"] and customers == ():
            errs.append(f"{at}: ne sağlayıcının ne müşterilerin CI'ını görür; provider ya da customers verin")
        limit = raw.get("connection_limit", 10)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
            errs.append(f"{at}: connection_limit 1–200 arasında bir tam sayı olmalı")
            limit = 10
        if _NAME.match(name):
            out.append(Consumer(name=name, description=desc, classes=cls, include_provider=bools["provider"],
                                customers=customers, include_retired=bools["retired"], connection_limit=limit))
    return out, errs


# ---------------------------------------------------------------------------------------------------------------
# Uygulama (sahip rolüyle)
# ---------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Step:
    """Planın bir adımı: ``kind`` create | update | disable | unchanged; ``text`` Türkçe açıklama."""

    kind: str
    consumer: str
    text: str


def _resolve_customers(conn: Any, items: Sequence[str]) -> tuple[list[str], list[str], dict[str, str]]:
    """Müşteri adı ya da sys_id → müşteri bayraklı şirketin kanonik sys_id'si (``ref.customer_of`` ile aynı anlam)."""
    ids: list[str] = []
    errs: list[str] = []
    names: dict[str, str] = {}
    for item in items:
        if _SYSID.match(item):
            row = conn.execute("SELECT ref.customer_of(%s), (SELECT name FROM ref.core_company WHERE sys_id = %s)",
                               (item, item)).fetchone()
        else:
            row = conn.execute(
                """SELECT ref.customer_of(cc.sys_id::text), cc.name
                     FROM ref.core_company cc
                    WHERE cc.name_key = meta.name_key(%s, true)
                    ORDER BY cc.canonical IS NULL DESC LIMIT 1""", (item,)).fetchone()
        if row is None or row[0] is None:
            errs.append(f"müşteri bulunamadı ya da müşteri bayraklı değil: {item}")
            continue
        cid = str(row[0]).strip()
        if cid not in ids:
            ids.append(cid)
        canon = conn.execute("SELECT name FROM ref.core_company WHERE sys_id = %s", (cid,)).fetchone()
        names[cid] = canon[0] if canon else (row[1] or cid)
    return ids, errs, names


def _class_errors(conn: Any, classes: Iterable[str]) -> list[str]:
    known = {r[0] for r in conn.execute(
        "SELECT name FROM meta.sys_db_object WHERE is_cmdb_class AND name = ANY(%s)", (list(classes),))}
    return [c for c in classes if c not in known]


def plan(conn: Any, consumers: Sequence[Consumer]) -> tuple[list[Step], list[str], dict[str, dict[str, Any]]]:
    """İstenen durum ile veritabanının farkı. Dönüş: adımlar, hatalar (varsa uygulanmaz), tüketici → kayıt değerleri.
    Var olan rol başka bir role üyeyse ya da ayrıcalıklıysa reddedilir (bir servis rolü tüketiciye çevrilemez)."""
    errs: list[str] = []
    desired: dict[str, dict[str, Any]] = {}
    for c in consumers:
        bad = _class_errors(conn, c.classes or ())
        if bad:
            errs.append(f"{c.name}: veritabanında olmayan CI sınıfı: {', '.join(bad)}")
        cust: list[str] | None = None
        names: dict[str, str] = {}
        if c.customers is not None:
            cust, cerrs, names = _resolve_customers(conn, c.customers)
            errs += [f"{c.name}: {e}" for e in cerrs]
        role = conn.execute(
            """SELECT r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls,
                      array(SELECT g.rolname FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid
                             WHERE m.member = r.oid AND g.rolname <> %s)
                 FROM pg_roles r WHERE r.rolname = %s""", (READER_ROLE, c.role)).fetchone()
        if role is not None and (role[0] or role[1]):
            errs.append(f"{c.name}: {c.role} rolü ayrıcalıklı ya da başka bir role üye ({', '.join(role[1]) or 'öznitelik'});"
                        " tüketici rolü yalnız okuyucu grubuna üye olabilir")
        desired[c.name] = {"role_name": c.role, "name": c.name, "description": c.description,
                           "classes": list(c.classes) if c.classes else None, "include_provider": c.include_provider,
                           "customers": cust, "include_retired": c.include_retired,
                           "connection_limit": c.connection_limit, "role_exists": role is not None,
                           "customer_names": names}
    current = {r[0]: r for r in conn.execute(
        """SELECT name, role_name, description, classes, include_provider, customers, include_retired,
                  connection_limit, enabled FROM meta.share_consumer""").fetchall()}
    steps: list[Step] = []
    for name, d in desired.items():
        scope = scope_text(d["classes"], d["include_provider"], d["customers"], d["include_retired"], d["customer_names"])
        cur = current.get(name)
        if cur is None:
            steps.append(Step("create", name, f"{name}: yeni tüketici ({d['role_name']}, en çok {d['connection_limit']}"
                                              f" bağlantı); {scope}"))
            continue
        same = (cur[2] == d["description"] and (cur[3] or None) == d["classes"] and cur[4] == d["include_provider"]
                and (list(cur[5]) if cur[5] is not None else None) == d["customers"] and cur[6] == d["include_retired"]
                and cur[7] == d["connection_limit"] and cur[8])
        steps.append(Step("unchanged", name, f"{name}: değişiklik yok") if same and d["role_exists"]
                     else Step("update", name, f"{name}: güncellenecek; {scope}"))
    for name, cur in current.items():
        if name not in desired and cur[8]:
            steps.append(Step("disable", name, f"{name}: dosyada yok, kapatılacak ({cur[1]} girişi kapanır, satırlar "
                                               "anında kesilir; kayıt ve denetim izi kalır)"))
    return steps, errs, desired


def apply(conn: Any, consumers: Sequence[Consumer], actor: str) -> list[Step]:
    """İstenen durumu tek işlemde uygular (sahip rolüyle; ``CREATEROLE`` gerekir). Hata varsa hiçbir şey değişmez
    (``ValueError``). Giriş rolü parolasızdır: kurumun sertifikası ve ``pg_hba`` ile bağlanır (docs/19)."""
    from psycopg import sql

    if not actor or len(actor) > 200:
        raise ValueError("uygulayan kişi (--by) 1–200 karakter olmalı")
    with conn.transaction():
        steps, errs, desired = plan(conn, consumers)
        if errs:
            raise ValueError("; ".join(errs))
        conn.execute("SELECT set_config('evren.actor', %s, true)", (actor,))
        for step in steps:
            if step.kind == "disable":
                role = conn.execute("SELECT role_name FROM meta.share_consumer WHERE name = %s",
                                    (step.consumer,)).fetchone()[0]
                conn.execute("UPDATE meta.share_consumer SET enabled = false, updated_at = now(), updated_by = %s "
                             "WHERE name = %s", (actor, step.consumer))
                if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                    conn.execute(sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(role)))
                    conn.execute(sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(READER_ROLE), sql.Identifier(role)))
                continue
            if step.kind == "unchanged":
                continue
            d = desired[step.consumer]
            role = sql.Identifier(d["role_name"])
            limit = sql.Literal(int(d["connection_limit"]))
            if d["role_exists"]:
                conn.execute(sql.SQL("ALTER ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
                                     "CONNECTION LIMIT {}").format(role, limit))
            else:
                conn.execute(sql.SQL("CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
                                     "CONNECTION LIMIT {}").format(role, limit))
            conn.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(READER_ROLE), role))
            conn.execute(
                """INSERT INTO meta.share_consumer (role_name, name, description, classes, include_provider, customers,
                                                    include_retired, connection_limit, enabled, updated_at, updated_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, true, now(), %s)
                   ON CONFLICT (role_name) DO UPDATE SET
                     description = EXCLUDED.description, classes = EXCLUDED.classes,
                     include_provider = EXCLUDED.include_provider, customers = EXCLUDED.customers,
                     include_retired = EXCLUDED.include_retired, connection_limit = EXCLUDED.connection_limit,
                     enabled = true, updated_at = now(), updated_by = EXCLUDED.updated_by""",
                (d["role_name"], d["name"], d["description"], d["classes"], d["include_provider"], d["customers"],
                 d["include_retired"], d["connection_limit"], actor))
    return steps


def consumers_view(conn: Any) -> list[dict[str, Any]]:
    """Kayıtlı tüketiciler (panel ve araç): ad, açıklama, rol, kapsam cümlesi, bağlantı sınırı, açık mı, son değişiklik."""
    rows = conn.execute(
        """SELECT s.name, s.description, s.role_name, s.classes, s.include_provider, s.customers, s.include_retired,
                  s.connection_limit, s.enabled, s.updated_at, s.updated_by,
                  (SELECT jsonb_object_agg(cc.sys_id, cc.name) FROM ref.core_company cc
                    WHERE cc.sys_id::text = ANY(coalesce(s.customers, '{}'))) AS names
             FROM meta.share_consumer s ORDER BY s.enabled DESC, s.name""").fetchall()
    out = []
    for r in rows:
        names = {k.strip(): v for k, v in (r[11] or {}).items()}
        out.append({"name": r[0], "description": r[1], "role": r[2], "classes": r[3], "include_provider": r[4],
                    "customers": [names.get(c, c) for c in r[5]] if r[5] is not None else None,
                    "include_retired": r[6], "connection_limit": r[7], "enabled": r[8],
                    "updated_at": r[9].isoformat() if r[9] else None, "updated_by": r[10],
                    "scope": scope_text(r[3], r[4], r[5], r[6], names)})
    return out


# ---------------------------------------------------------------------------------------------------------------
# Politikaya bağlı türetilmiş değerler (görev çalışanı)
# ---------------------------------------------------------------------------------------------------------------
def worst_state(states: Iterable[str]) -> str | None:
    """Birden çok ürünün (işletim sistemi, yazılım/donanım modeli) en kötü destek durumu."""
    got = [s for s in states if s]
    return min(got, key=_STATE_ORDER.index) if got else None


def refresh_support(conn: Any, md: Any, *, today: date | None = None) -> int:
    """``gov.ci_support``'u yürürlükteki politikadan yeniden hesaplar (tek işlem; okuyan tüketici eski ya da yeni
    hâli bütün görür). İşletim sisteminin katalog satırı normalleştirmenin, ürün ve destek sonu yaşam sonu kataloğunun
    kendi SQL'iyle; durum ``Product.state`` ile (Yaşam sonu radarıyla aynı anlam). Dönüş: yazılan satır sayısı."""
    from .lifecycle import SUPPORT_END_FIELDS, classify_sql
    from .normalization import os_classify_sql

    today = today or date.today()
    life = md.lifecycle_policy
    norm = md.normalization_policy
    products = {p.id: p for p in life.products}
    os_sql, os_params = os_classify_sql(md, norm, "c")
    os_kinds, sw_kinds = SUPPORT_END_FIELDS["evren_os_end_of_support"], SUPPORT_END_FIELDS["evren_end_of_support"]
    osp_sql, osp_params = classify_sql(md, [p for p in life.products if p.kind in os_kinds], "c")
    swp_sql, swp_params = classify_sql(md, [p for p in life.products if p.kind in sw_kinds], "c")
    entries = {e.id: e for e in norm.operating_systems}
    rows = conn.execute(
        f"""SELECT sys_id, os_id, os_product, product FROM (
              SELECT c.sys_id, {os_sql} AS os_id, {osp_sql} AS os_product, {swp_sql} AS product
                FROM cmdb.cmdb_ci c) x
             WHERE os_id IS NOT NULL OR os_product IS NOT NULL OR product IS NOT NULL""",  # noqa: S608  # nosec B608 - SQL modüllerden, değerler parametre
        [*os_params, *osp_params, *swp_params]).fetchall()
    out = []
    for sys_id, os_id, osp, swp in rows:
        e = entries.get(os_id) if os_id else None
        po, ps = products.get(osp) if osp else None, products.get(swp) if swp else None
        state = worst_state(p.state(today, life.warn_months) for p in (po, ps) if p is not None)
        out.append((sys_id, os_id, e.label if e else None, e.family if e else None,
                    po.end if po else None, ps.end if ps else None, state))
    with conn.transaction():
        conn.execute("DELETE FROM gov.ci_support")
        if out:
            with conn.cursor() as cur:
                with cur.copy("COPY gov.ci_support (sys_id, os_id, os_name, os_family, os_end_of_support, end_of_support,"
                              " support_status) FROM STDIN") as cp:
                    for row in out:
                        cp.write_row(row)
        conn.execute("UPDATE gov.ci_support_run SET computed_at = now(), items = %s, warn_months = %s WHERE id = 1",
                     (len(out), life.warn_months))
    return len(out)
