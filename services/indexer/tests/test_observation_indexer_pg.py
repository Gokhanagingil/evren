"""Kaynak gözlemlerinin dizinlenmesi (V2, F1-51, ADR-0106): gerçek PostgreSQL (``evren_app_indexer`` rolü, yürürlükteki
politika), taklit OpenSearch ve Kafka. Gerçek OpenSearch ile akış ``tools/dev_stack.py smoke``'tadır (U10'da gerçek
hacimle ölçülür).
"""
from __future__ import annotations

import dataclasses
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

REPO = Path(__file__).resolve().parents[3]
for p in (REPO / "packages/evren-core/src", REPO / "services/reconciler", REPO / "services/indexer"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

if not os.environ.get("EVREN_TEST_PG"):
    pytest.skip("EVREN_TEST_PG tanımlı değil", allow_module_level=True)

import psycopg  # noqa: E402

from evren_core.messaging import TOPIC_CI_CHANGED, TOPIC_OBSERVATION, encode_observation  # noqa: E402
from evren_core.metadata import load_metadata  # noqa: E402
from evren_core.observation import INDEX, ObservationPolicy, Observer  # noqa: E402
from evren_core.opensearch_client import OpenSearchError  # noqa: E402
from evren_indexer import CiIndexer, IndexerConfig, IndexerWorker, ObservationIndexer  # noqa: E402

T0 = datetime(2026, 12, 1, 12, tzinfo=UTC)


class FakeOpenSearch:
    """Yalnız gözlem dizininin kullandığı işlemler; yukarı yazma ve tarihe göre silme anlamıyla."""

    def __init__(self) -> None:
        self.indices: dict[str, dict[str, dict[str, Any]]] = {}
        self.aliases: dict[str, str] = {}
        self.fail = False
        self.created = 0

    def index_exists(self, index: str) -> bool:
        return index in self.indices

    def create_index(self, index: str, body: Any) -> None:
        if index == INDEX:
            assert body["mappings"]["properties"]["fields"]["enabled"] is False  # değerler aranmaz
        self.indices[index] = {}
        self.created += 1

    def bulk_upsert(self, index: str, docs: Any, *, insert_only: dict[str, Any], refresh: bool = False) -> int:
        if self.fail:
            raise OpenSearchError("test")
        docs = list(docs)
        for d in docs:
            cur = self.indices[index].get(d["id"])
            self.indices[index][d["id"]] = {**cur, **d} if cur else {**d, **insert_only}
        return len(docs)

    def delete_by_query(self, index: str, query: dict[str, Any]) -> int:
        store = self.indices.get(index, {})
        if "match_all" in query:
            n = len(store)
            store.clear()
            return n
        lt = query["range"]["last_seen"]["lt"]
        old = [k for k, d in store.items() if d["last_seen"] < lt]
        for k in old:
            del store[k]
        return len(old)

    # CI dizini için (karışık okuma sınaması)
    def alias_targets(self, alias: str) -> list[str]:
        return [self.aliases[alias]] if alias in self.aliases else []

    def point_alias(self, alias: str, index: str) -> list[str]:
        self.aliases[alias] = index
        return []

    def bulk_index(self, index: str, docs: Any, *, refresh: bool = False) -> int:
        if self.fail:
            raise OpenSearchError("test")
        return len(list(docs))

    def request(self, *a: Any, **k: Any) -> None:
        return None


class Msg:
    def __init__(self, topic: str, key: bytes, value: bytes | None, offset: int, partition: int = 0) -> None:
        self._t, self._k, self._v, self._o, self._p = topic, key, value, offset, partition

    def topic(self) -> str:
        return self._t

    def key(self) -> bytes:
        return self._k

    def value(self) -> bytes | None:
        return self._v

    def offset(self) -> int:
        return self._o

    def partition(self) -> int:
        return self._p

    def error(self) -> None:
        return None


class FakeConsumer:
    def __init__(self, msgs: list[Msg]) -> None:
        self.msgs, self.stored, self.seeks = msgs, [], []

    def consume(self, num_messages: int, timeout: float) -> list[Msg]:
        out, self.msgs = self.msgs, []
        return out

    def store_offsets(self, message: Msg) -> None:
        self.stored.append((message.topic(), message.offset()))

    def seek(self, tp: Any) -> None:
        self.seeks.append(tp)


@pytest.fixture(scope="session")
def metadata():
    return load_metadata(REPO / "metadata")


@pytest.fixture
def conn():
    with psycopg.connect(autocommit=True) as c, c.transaction(force_rollback=True):
        c.execute("SET ROLE evren_app_indexer")
        yield c


def obs(ds: str = "BMC", key: str = "h-1", **fields: Any) -> dict[str, Any]:
    o = Observer(ObservationPolicy(), ds, uuid4(), values=True)
    return o.observe({"_kind": "Host", "key": key, "name": key, **fields}, [], T0)


def test_index_is_created_once_and_upsert_keeps_first_seen(conn, metadata):
    fake = FakeOpenSearch()
    clock = [T0]
    ox = ObservationIndexer(fake, metadata, clock=lambda: clock[0])
    assert ox.ensure() is True and ox.ensure() is False and fake.created == 1
    assert ox.write(conn, [obs(serial="CZ1")]) == 1
    clock[0] = T0 + timedelta(days=3)
    assert ox.write(conn, [obs(serial="CZ2")]) == 1
    (doc,) = fake.indices[INDEX].values()
    assert doc["first_seen"] == T0.isoformat() and doc["last_seen"] == clock[0].isoformat()
    assert doc["fields"]["serial"] == "CZ2" and "CZ2" in doc["text"] and "h-1" in doc["text"]


def test_policy_in_force_refilters_and_restricted_sources_never_reach_the_index(conn, metadata):
    md = dataclasses.replace(metadata, observation={**metadata.observation, "extra_exclude": [
        {"kind": "field", "value": "serial", "reason": "Kurum kararı: seri numarası gözleme yazılmaz"}]})
    fake = FakeOpenSearch()
    ox = ObservationIndexer(fake, md, clock=lambda: T0)
    ox.ensure()
    # Bağlayıcı süzmemiş olsa bile (eski sürüm) dizinleyici dışlar: alan, güvenlik duruşu rolü, kişi türü
    defender = obs("Defender", "m-1")
    person = {**obs("ServiceNow", "u-1"), "type": "sys_user"}
    assert ox.write(conn, [obs(serial="CZ9"), defender, person]) == 1 and ox.dropped == 2
    (doc,) = fake.indices[INDEX].values()
    assert "serial" not in doc["fields"] and "serial" in doc["excluded"] and doc["data_source"] == "BMC"


def test_purge_removes_observations_not_seen_within_retention_and_everything_when_disabled(conn, metadata):
    fake = FakeOpenSearch()
    clock = [T0]
    ox = ObservationIndexer(fake, metadata, clock=lambda: clock[0])
    ox.ensure()
    ox.write(conn, [obs(key="eski")])
    clock[0] = T0 + timedelta(days=40)
    ox.write(conn, [obs(key="yeni")])
    clock[0] = T0 + timedelta(days=61)   # saklama 60 gün: "eski" 61 gündür görülmedi
    assert ox.purge(conn, force=True) == 1 and [d["key"] for d in fake.indices[INDEX].values()] == ["yeni"]
    assert ox.purge(conn) is None        # saatte bir
    off = ObservationIndexer(fake, dataclasses.replace(metadata, observation={"enabled": False}), clock=lambda: T0)
    assert off.purge(conn, force=True) == 1 and fake.indices[INDEX] == {}


def worker(fake: FakeOpenSearch, metadata) -> IndexerWorker:
    cfg = IndexerConfig(conninfo="", opensearch=None, worker_id="obs-test")  # type: ignore[arg-type]
    return IndexerWorker(cfg, metadata, consumer_factory=lambda: None, client=fake,  # type: ignore[arg-type]
                         topic_partition=lambda t, p, o: (t, p, o))


def test_mixed_batch_indexes_observations_skips_bad_ones_and_rewinds_on_failure(conn, metadata):
    fake = FakeOpenSearch()
    ix = CiIndexer(conn, metadata, fake)
    ix.ensure()
    ox = ObservationIndexer(fake, metadata, clock=lambda: T0)
    ox.ensure()
    w = worker(fake, metadata)
    good = obs(key="h-7")
    msgs = [Msg(TOPIC_OBSERVATION, b"BMC:x", encode_observation(good), 3, 1),
            Msg(TOPIC_OBSERVATION, b"BMC:y", json.dumps({"id": "kotu"}).encode(), 4, 1),
            Msg(TOPIC_CI_CHANGED, b"f" * 32, b"{}", 8, 0)]
    c = FakeConsumer(msgs)
    w.poll_once(c, ix, ox, conn)
    assert list(fake.indices[INDEX]) == [good["id"]] and w.observed == 1 and w.failed == 1
    assert sorted(c.stored) == [(TOPIC_CI_CHANGED, 8), (TOPIC_OBSERVATION, 3), (TOPIC_OBSERVATION, 4)]
    fake.fail = True
    bad = FakeConsumer([Msg(TOPIC_OBSERVATION, b"BMC:x", encode_observation(obs(key="h-8")), 9, 2)])
    with pytest.raises(OpenSearchError):
        w.poll_once(bad, ix, ox, conn)
    assert bad.stored == [] and bad.seeks == [(TOPIC_OBSERVATION, 2, 9)]


def test_indexer_role_reads_policy_in_force_but_not_source_data(conn):
    conn.execute("SELECT count(*) FROM meta.policy_in_force")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
        conn.execute("SELECT observation_profile FROM ingest.source_run")
