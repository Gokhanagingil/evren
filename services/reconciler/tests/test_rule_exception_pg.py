"""Kural istisnaları (K1.3, ADR-0047, göç 0042): API açar ve karar verir, uzlaştırıcı uygular ve süresi dolanı kapatır.

İstisna kuralı değiştirmez; tek bir CI'ın tek bir alanına (öznitelik engeli) veya tek bir kaynak kaydına (yok sayma,
birleştirme yasağı) uygulanır. Etki her zaman uzlaştırıcıdan geçer (kural 1), istisna silinmez.
"""
from __future__ import annotations

import uuid

import psycopg
import pytest
from test_store_pg import NOW, fetch, fetch_audit, rec

from evren_reconciler import ReconcilerStore


def _open(conn, kind: str, *, by: str = "talep@kurum", approver: str | None = "onay@kurum", days: int = 30,
          **target) -> str:
    """İstisnayı API'nin rolüyle açar ve (verilirse) ikinci kişiyle onaylar."""
    conn.execute("SET ROLE evren_app_api")
    try:
        cols = ["kind", *target, "reason", "requested_by"]
        vals = [kind, *target.values(), "Test gerekçesi: kaynak bu alanı yanlış okuyor", by]
        with conn.transaction():  # hata olursa rol geri alınabilsin diye kendi kayıt noktası
            sid = fetch(conn, f"""INSERT INTO ingest.rule_exception ({', '.join(cols)}, valid_until)
                                  VALUES ({', '.join(['%s'] * len(vals))}, now() + make_interval(days => %s))
                                  RETURNING sys_id""", *vals, days)[0][0]
            if approver:
                conn.execute("""UPDATE ingest.rule_exception SET status = 'active', decided_by = %s,
                                       decided_at = now() WHERE sys_id = %s""", (approver, sid))
        return sid
    finally:
        conn.execute("SET ROLE evren_app_reconciler")


def _revoke(conn, sid: str, by: str = "onay@kurum") -> None:
    conn.execute("SET ROLE evren_app_api")
    try:
        conn.execute("""UPDATE ingest.rule_exception SET status = 'revoked', ended_by = %s, ended_at = now(),
                               end_note = 'test' WHERE sys_id = %s""", (by, sid))
    finally:
        conn.execute("SET ROLE evren_app_reconciler")


def _ram(conn, ci: str):
    return fetch(conn, "SELECT class_attributes->>'ram' FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0][0]


def _server(store: ReconcilerStore, tag: str) -> str:
    """Keşif 8 GB, sanallaştırma 16 GB bildirir; donanımda sanallaştırma önce gelir (16 GB kazanır)."""
    bmc = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    ci = store.apply(rec("BMC", f"{tag}-b", bmc, name=f"srv-{tag}", serial_number=f"CZJ{tag.upper()}01",
                         os="RHEL 9.4", ram=8192)).ci_sys_id
    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    res = store.apply(rec("vCenter", f"{tag}-v", vc, name=f"srv-{tag}", serial_number=f"CZJ{tag.upper()}01",
                          ram=16384, cpu_count=4))
    assert res.ci_sys_id == ci, res
    return ci


def test_attribute_block_hands_the_field_to_the_next_source_and_lifting_restores_it(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    ci = _server(store, "ex1")
    assert _ram(as_reconciler, ci) == "16384"

    pending = _open(as_reconciler, "attribute_block", approver=None, ci_sys_id=ci, attribute="ram",
                    blocked_source="vCenter")
    assert store.apply_exceptions() == []  # onaysız istisnanın etkisi yok
    assert _ram(as_reconciler, ci) == "16384"
    as_reconciler.execute("SET ROLE evren_app_api")
    as_reconciler.execute("""UPDATE ingest.rule_exception SET status = 'active', decided_by = 'onay@kurum',
                                    decided_at = now() WHERE sys_id = %s""", (pending,))
    as_reconciler.execute("SET ROLE evren_app_reconciler")

    [res] = store.apply_exceptions()
    assert res.outcome == "exception_applied" and res.ci_sys_id == ci
    assert _ram(as_reconciler, ci) == "8192"  # sıradaki yetkili kaynak (keşif) kazandı
    winners = fetch(as_reconciler, "SELECT winners->'ram' FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s",
                    ci)[0][0]
    assert winners["source"] == "BMC" and winners["excepted"] == ["vCenter"]
    reasons = fetch_audit(as_reconciler, """SELECT reason, old_value, new_value FROM audit.ci_change
                                             WHERE ci_sys_id = %s AND attribute = 'ram' ORDER BY id DESC
                                             LIMIT 1""", ci)
    assert reasons[0][0] == "exception"
    assert fetch(as_reconciler, "SELECT applied FROM ingest.rule_exception WHERE sys_id = %s", pending)[0][0] is True
    assert store.apply_exceptions() == []  # bir kez uygulanır

    # Sonraki keşif turu da engele uyar: sanallaştırmanın değeri yine yok sayılır
    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    store.apply(rec("vCenter", "ex1-v", vc, name="srv-ex1", serial_number="CZJEX101", ram=32768, cpu_count=4))
    assert _ram(as_reconciler, ci) == "8192"

    _revoke(as_reconciler, pending)
    [res] = store.apply_exceptions()
    assert res.outcome == "exception_lifted" and _ram(as_reconciler, ci) == "32768"
    state = fetch(as_reconciler, "SELECT winners->'ram' FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = %s",
                  ci)[0][0]
    assert state["source"] == "vCenter" and "excepted" not in state


def test_attribute_block_without_another_source_clears_the_value(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    ci = _server(store, "ex2")
    _open(as_reconciler, "attribute_block", ci_sys_id=ci, attribute="os", blocked_source="BMC")
    store.apply_exceptions()
    assert fetch(as_reconciler, "SELECT class_attributes->>'os' FROM cmdb.cmdb_ci WHERE sys_id = %s", ci)[0][0] is None


def test_expired_exception_is_closed_and_its_effect_undone(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    ci = _server(store, "ex3")
    sid = _open(as_reconciler, "attribute_block", ci_sys_id=ci, attribute="ram", blocked_source="vCenter")
    store.apply_exceptions()
    assert _ram(as_reconciler, ci) == "8192"
    # Zamanı ileri saramayız (tek işlem: now() sabit); süreyi sahip rolüyle geçmişe çekeriz (koruma tetikleyicisi
    # yalnızca bu test için devre dışı, işlem sonunda geri alınır)
    as_reconciler.execute("RESET ROLE")
    as_reconciler.execute("ALTER TABLE ingest.rule_exception DISABLE TRIGGER rule_exception_guard")
    as_reconciler.execute("""UPDATE ingest.rule_exception SET requested_at = now() - interval '10 days',
                                    valid_until = now() - interval '1 day' WHERE sys_id = %s""", (sid,))
    as_reconciler.execute("ALTER TABLE ingest.rule_exception ENABLE TRIGGER rule_exception_guard")
    as_reconciler.execute("SET ROLE evren_app_reconciler")

    [res] = store.apply_exceptions()
    assert res.outcome == "exception_lifted" and _ram(as_reconciler, ci) == "16384"
    status, ended, until, applied = fetch(as_reconciler, """SELECT status, ended_at, valid_until, applied
                                                             FROM ingest.rule_exception WHERE sys_id = %s""", sid)[0]
    assert (status, applied) == ("expired", False) and ended == until


def test_no_merge_sends_a_rule_match_to_the_queue_and_blocks_the_decision(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    bmc = store.start_run(uuid.uuid4(), "BMC", started_at=NOW)
    ci = store.apply(rec("BMC", "nm-b", bmc, name="srv-nm", serial_number="CZJNM0001", os="RHEL 9.4")).ci_sys_id
    _open(as_reconciler, "no_merge", data_source="vCenter", source_key="nm-v", ci_sys_id=ci)

    vc = store.start_run(uuid.uuid4(), "vCenter", started_at=NOW)
    res = store.apply(rec("vCenter", "nm-v", vc, name="srv-nm", serial_number="CZJNM0001", ram=4096))
    assert res.outcome == "review" and res.ci_sys_id is None  # seri eşleşse de otomatik bağlanmadı
    assert not fetch(as_reconciler, "SELECT 1 FROM ingest.identity_link WHERE source_key = 'nm-v' AND active")
    mc, reason, candidates = fetch(as_reconciler, """SELECT sys_id, reason, candidates FROM ingest.match_candidate
                                                      WHERE source_key = 'nm-v' AND status = 'open'""")[0]
    assert "birleştirme yasağı" in reason and ci not in [c[0] for c in (candidates or [])]

    # Kuyruk kararıyla da bu CI'a bağlanamaz (API de reddeder; uzlaştırıcı ikinci savunma hattı)
    as_reconciler.execute("SET ROLE evren_app_api")
    as_reconciler.execute("""UPDATE ingest.match_candidate SET status = 'accepted', decision = 'merge', decision_ci = %s,
                                    decided_by = 'analist@kurum', decided_at = now() WHERE sys_id = %s""", (ci, mc))
    as_reconciler.execute("SET ROLE evren_app_reconciler")
    [res] = store.apply_decisions()
    assert res.outcome == "decision_blocked"
    err = fetch(as_reconciler, "SELECT apply_error FROM ingest.match_candidate WHERE sys_id = %s", mc)[0][0]
    assert "Birleştirme yasağı" in err
    assert not fetch(as_reconciler, "SELECT 1 FROM ingest.identity_link WHERE source_key = 'nm-v' AND active")


def test_ignored_record_closes_its_queue_item_and_is_resolved_again_when_lifted(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    zb = store.start_run(uuid.uuid4(), "Zabbix", started_at=NOW)
    assert store.apply(rec("Zabbix", "lab-1", zb, ip_address="10.99.0.1")).outcome == "insufficient"
    sid = _open(as_reconciler, "ignore_record", data_source="Zabbix", source_key="lab-1")

    [res] = store.apply_exceptions()
    assert res.outcome == "exception_applied"
    assert fetch(as_reconciler, """SELECT status, decided_by FROM ingest.match_candidate
                                    WHERE source_key = 'lab-1'""") == [("expired", "evren_reconciler")]
    # Yeni tur: kayıt saklanır ama çözümlenmez, kuyruğa girmez
    zb2 = store.start_run(uuid.uuid4(), "Zabbix", started_at=NOW)
    res = store.apply(rec("Zabbix", "lab-1", zb2, ip_address="10.99.0.2"))
    assert res.outcome == "ignored" and res.ci_sys_id is None
    assert fetch(as_reconciler, "SELECT attributes->>'ip_address' FROM ingest.source_record WHERE source_key = 'lab-1'"
                 )[0][0] == "10.99.0.2"
    assert not fetch(as_reconciler, "SELECT 1 FROM ingest.match_candidate WHERE source_key = 'lab-1' AND status = 'open'")

    _revoke(as_reconciler, sid)
    [res] = store.apply_exceptions()
    assert res.outcome == "exception_lifted"
    # Yok sayma kalkınca kayıt beklemeden yeniden çözümlenir (içerik değişmemiş olsa da)
    assert fetch(as_reconciler, """SELECT kind FROM ingest.match_candidate WHERE source_key = 'lab-1'
                                    AND status = 'open'""") == [("insufficient",)]


def test_exception_rows_are_guarded(as_reconciler, metadata):
    store = ReconcilerStore(as_reconciler, metadata, clock=lambda: NOW)
    ci = _server(store, "ex4")
    with pytest.raises(psycopg.errors.CheckViolation), as_reconciler.transaction():
        _open(as_reconciler, "attribute_block", by="ayni@kurum", approver="ayni@kurum", ci_sys_id=ci, attribute="ram",
              blocked_source="vCenter")  # açan onaylayamaz (dört göz)
    with pytest.raises(psycopg.errors.CheckViolation), as_reconciler.transaction():
        _open(as_reconciler, "attribute_block", days=400, ci_sys_id=ci, attribute="ram", blocked_source="vCenter")
    with pytest.raises(psycopg.errors.CheckViolation), as_reconciler.transaction():
        _open(as_reconciler, "ignore_record", ci_sys_id=ci, attribute="ram", blocked_source="vCenter")  # tür alanları
    sid = _open(as_reconciler, "attribute_block", ci_sys_id=ci, attribute="ram", blocked_source="vCenter")
    with pytest.raises(psycopg.errors.UniqueViolation), as_reconciler.transaction():
        _open(as_reconciler, "attribute_block", ci_sys_id=ci, attribute="ram", blocked_source="vCenter")  # tek açık
    as_reconciler.execute("SET ROLE evren_app_api")
    try:
        for bad in ("UPDATE ingest.rule_exception SET status = 'pending' WHERE sys_id = %s",
                    "UPDATE ingest.rule_exception SET status = 'expired' WHERE sys_id = %s",  # süresi dolmadı
                    "UPDATE ingest.rule_exception SET decided_by = 'baska@kurum' WHERE sys_id = %s"):
            with pytest.raises(psycopg.errors.CheckViolation), as_reconciler.transaction():
                as_reconciler.execute(bad, (sid,))
    finally:
        as_reconciler.execute("SET ROLE evren_app_reconciler")
    as_reconciler.execute("RESET ROLE")  # sahip rolü bile hedefi değiştiremez, silemez
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_reconciler.transaction():
            as_reconciler.execute("UPDATE ingest.rule_exception SET attribute = 'cpu_count' WHERE sys_id = %s", (sid,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_reconciler.transaction():
            as_reconciler.execute("DELETE FROM ingest.rule_exception WHERE sys_id = %s", (sid,))
    finally:
        as_reconciler.execute("SET ROLE evren_app_reconciler")
