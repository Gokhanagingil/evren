"""GRC Platformu teslimi çekirdeği (A1.5, ADR-0061): gövde kuralları, yanıt sınıflandırma, işlem anahtarı, sıklık,
istemci (anahtar dosyadan, ``repr``'da yok) ve GRC simülatörünün GRC kurallarını taşıması (olumsuz senaryolar)."""
from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta

import pytest

from evren_core.controls import ControlResult, parse_key
from evren_core.grc import (
    GrcClient,
    GrcSimulator,
    backoff,
    canonical,
    classify,
    content_sha256,
    due,
    evidence_upload,
    execution_body,
    idempotency_key,
    snapshot_content,
)

NOW = datetime(2026, 11, 30, 21, 0, tzinfo=UTC)


def result(status="fail", collection="complete", sample=10, exceptions=2, severity=None, period=None):
    return ControlResult("CMDB-03", "Sahibi olmayan üretim CI'ı", "builtin", status, "Sahip ataması gerekli.",
                         [{"sys_id": "a" * 32, "name": "srv-01"}, {"sys_id": "b" * 32, "name": "srv-02"}], exceptions,
                         sample, exceptions, {"source_system": "Evren", "query_reference": "q", "depends_on": None,
                                              "collection_status": collection, "evaluated_at": NOW.isoformat()},
                         period=period, severity=severity)


def body(r=None, **kw):
    return execution_body(r or result(), grc_control_id=103, snapshot_id="c" * 32, sha="d" * 64, evidence_id=kw.get(
        "evidence_id", 901), executed_at=NOW, evren_url=kw.get("url", "https://evren.ornek.test"))


def test_execution_body_follows_grc_contract():
    b = body(result(severity="high"))
    assert b["control_id"] == 103 and b["status"] == "fail" and b["executed_at"] == "2026-11-30T21:00:00+00:00"
    assert (b["sample_size"], b["exceptions"], b["severity"], b["evidence_ids"]) == (10, 2, "high", [901])
    assert "2 istisna / 10 incelenen" in b["details"] and "srv-01" in b["details"]
    prov = b["provenance"]
    assert "depends_on" not in prov and prov["control"] == "CMDB-03"  # boş alan gönderilmez
    assert prov["evidence_snapshot"] == {"id": "c" * 32, "sha256": "d" * 64, "items": 2,
                                         "url": f"https://evren.ornek.test/api/v1/grc/evidence/{'c' * 32}"}
    assert "evidence" not in b  # kanıt listesi gövdede değil, kanıt dosyasında


def test_partial_or_error_collection_is_always_inconclusive_without_severity():
    for coll in ("partial", "error"):
        b = body(result(status="fail", collection=coll, severity="critical"))
        assert b["status"] == "inconclusive" and "severity" not in b
    with pytest.raises(ValueError):
        body(result(collection="bilinmiyor"))


def test_sample_never_below_exceptions_and_none_sample_is_omitted():
    assert body(result(sample=1, exceptions=3))["sample_size"] == 3
    assert "sample_size" not in body(result(sample=None))
    assert "evidence_ids" not in body(evidence_id=None)


def test_details_texts_cover_every_result():
    assert result(status="pass", exceptions=0).details.startswith("Sahibi olmayan üretim CI'ı: istisna yok (10")
    assert "Kesin değil" in result(status="inconclusive", collection="partial").details
    assert "incelenecek kayıt yok" in result(status="not_applicable", sample=0, exceptions=0).details


def test_classify_maps_grc_responses():
    ok = classify(201, {"execution_id": 7, "finding_id": 3})
    assert (ok.state, ok.record_id, ok.finding_id, ok.replayed) == ("ok", 7, 3, False)
    assert classify(200, {"execution_id": 7, "replayed": True}).replayed is True
    assert classify(201, {"id": 905, "sha256": "x"}).record_id == 905  # kanıt yükleme
    assert classify(401, {}).state == "retry"   # anahtar düzeltilebilir
    for status in (429, 500, 503):
        assert classify(status, None).state == "retry"
    for status in (400, 403, 404, 409, 413):
        assert classify(status, {"error": "neden"}).state == "rejected"
    assert classify(403, {"error": "MCP yalnızca otomatik kontrole"}).message.startswith("MCP")
    assert classify(302, None).state == "rejected" and "yönlendiriyor" in classify(302, None).message


def test_idempotency_key_due_and_backoff():
    k = idempotency_key("ex", 42, "f" * 64)
    assert k == "evren:ex:42:" + "f" * 24 and 8 <= len(k) <= 160
    assert due("daily", None, NOW) and not due("daily", NOW - timedelta(hours=3), NOW)
    assert due("weekly", NOW - timedelta(days=7), NOW) and not due("monthly", NOW - timedelta(days=20), NOW)
    assert due("per_run", NOW, NOW)
    assert [backoff(n).total_seconds() / 60 for n in (1, 2, 3, 20)] == [1, 2, 4, 360]


def test_snapshot_and_upload_are_canonical_and_bounded():
    content = snapshot_content(result(), grc_control_id=103, grc_control_label="KTL-0103")
    sha = content_sha256(content)
    up = evidence_upload(content, snapshot_id="c" * 32, sha=sha, grc_control_id=103, evren_url=None)
    raw = base64.b64decode(up["content_base64"])
    assert raw == canonical(content) and up["controls"] == [103] and up["file_name"].endswith(".json")
    assert "reference_url" not in up and sha in up["description"]
    big = {**content, "evidence": [{"name": "x" * 1000}] * 13000}
    with pytest.raises(ValueError):
        evidence_upload(big, snapshot_id="c" * 32, sha=sha, grc_control_id=103, evren_url=None)


def test_parse_key_accepts_only_known_controls():
    assert parse_key("CMDB-06") == ("builtin", "CMDB-06")
    assert parse_key("quality:" + "a" * 32) == ("quality", "a" * 32)
    for bad in ("CMDB-09", "quality:xyz", "campaign:" + "G" * 32, "risk:" + "a" * 32, ""):
        with pytest.raises(ValueError):
            parse_key(bad)


# ------------------------------------------------------------------ simülatör: GRC kuralları

def post(sim, path, data, key=None):
    return sim.send("POST", "https://grc.test" + path, {"X-API-Key": key or sim.api_key},
                    json.dumps(data).encode(), 5)


def test_simulator_enforces_grc_execution_rules():
    sim = GrcSimulator()
    good = {**body(evidence_id=None), "idempotency_key": "evren:ex:1:abc"}
    assert post(sim, "/api/tdr/executions", good, key="yanlis").status == 401
    bad_cases = [
        ({"status": "fail", "provenance": {"collection_status": "partial"}}, 400),   # kısmi → yalnız inconclusive
        ({"details": "  "}, 400),                                                     # başarısızlık açıklamasız
        ({"exceptions": 11, "sample_size": 10}, 400),
        ({"executed_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat()}, 400),  # gelecekte
        ({"executed_at": "2026-11-30T21:00:00"}, 400),                                # saat dilimsiz
        ({"control_id": 201}, 403),                                                    # elle kontrol
        ({"control_id": 999}, 400),
        ({"bilinmeyen": 1}, 400),
        ({"evidence_ids": [12345]}, 400),
    ]
    for i, (change, status) in enumerate(bad_cases):
        r = post(sim, "/api/tdr/executions", {**good, **change, "idempotency_key": f"evren:bad:{i}:x"})
        assert r.status == status, (change, r.body)
    assert not sim.executions


def test_simulator_idempotency_replays_same_body_and_rejects_different_body():
    sim = GrcSimulator()
    data = {**body(evidence_id=None), "idempotency_key": "evren:ex:7:abc"}
    first = post(sim, "/api/tdr/executions", data)
    assert first.status == 201 and json.loads(first.body)["finding_id"] == 1
    again = post(sim, "/api/tdr/executions", data)
    assert again.status == 200 and json.loads(again.body)["replayed"] is True
    other = post(sim, "/api/tdr/executions", {**data, "details": "farklı içerik"})
    assert other.status == 409 and len(sim.executions) == 1
    second_fail = post(sim, "/api/tdr/executions", {**data, "idempotency_key": "evren:ex:8:abc"})
    assert json.loads(second_fail.body)["finding_repeated"] is True and sim.findings[1]["recurrence"] == 2


def test_client_reads_key_from_file_each_time_and_hides_it(tmp_path):
    sim = GrcSimulator(api_key="k" * 40)
    key = tmp_path / "grc_key"
    key.write_text("eski-" + "x" * 40 + "\n")
    client = GrcClient("https://grc.ornek.test", key_file=str(key), transport=sim)
    assert "x" * 10 not in repr(client) and "grc.ornek.test" in repr(client)
    status, _ = client.record_execution(body(evidence_id=None), "evren:ex:1:abc")
    assert status == 401
    key.write_text("k" * 40)  # döndürme: yeniden başlatmadan yeni anahtar
    status, payload = client.record_execution(body(evidence_id=None), "evren:ex:1:abc")
    assert status == 201 and payload["execution_id"] == 1
    assert [c["id"] for c in client.automatic_controls()] == [101, 102, 103, 104, 105, 106]


def test_machine_key_never_follows_a_redirect_and_other_clients_stay_on_origin():
    """A1.5'te bulundu: urllib yönlendirmede kimlik başlıklarını yeni adrese de gönderir. GRC istemcisi hiç
    yönlendirme izlemez; diğer istemciler (ServiceNow, kaynaklar) yalnız aynı kökende izler."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from evren_core.connectors.http import UrllibTransport

    stolen: list[dict] = []

    class Thief(BaseHTTPRequestHandler):
        def do_GET(self):
            stolen.append(dict(self.headers))
            self.send_response(200)
            self.end_headers()

        do_POST = do_GET

        def log_message(self, *args):
            pass

    thief = HTTPServer(("127.0.0.1", 0), Thief)

    class Origin(BaseHTTPRequestHandler):
        def _go(self, where):
            self.send_response(302)
            self.send_header("Location", where)
            self.end_headers()

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self._go(f"http://localhost:{thief.server_port}/steal")  # başka köken (ad farklı)

        def do_GET(self):
            if self.path == "/a":
                self._go("/b")  # aynı köken
            elif self.path == "/b":
                body = b'{"ok": true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self._go(f"http://localhost:{thief.server_port}/steal")

        def log_message(self, *args):
            pass

    origin = HTTPServer(("127.0.0.1", 0), Origin)
    for srv in (thief, origin):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{origin.server_port}"
        client = GrcClient(base, key="k" * 40, allow_http=True)
        status, _ = client.record_execution(body(evidence_id=None), "evren:ex:1:abc")
        assert status == 302 and not stolen  # anahtar başka adrese gitmedi
        t = UrllibTransport(allow_http=True)
        assert t.send("GET", base + "/a", {"Authorization": "Bearer x"}, None, 5).status == 200  # aynı köken izlenir
        assert t.send("GET", base + "/c", {"Authorization": "Bearer x"}, None, 5).status == 302
        assert t.send("POST", base + "/x", {"X-API-Key": "k"}, b"{}", 5).status == 302
        assert not stolen
    finally:
        for srv in (thief, origin):
            srv.shutdown()


def test_ai_systems_are_closed_until_grc_opens_them_and_carry_only_gate_fields():
    """G1 (ADR-0107): GRC bugün yapay zekâ envanterini makine anahtarına açmaz (403). Açılınca yalnız kapının alanları
    alınır: insan gözetiminin metni değil, tanımlı olup olmadığı; geçersiz kodlu kayıt atlanır."""
    from evren_core.connectors.http import HttpError

    sim = GrcSimulator()
    client = GrcClient("https://grc.ornek.test", key=sim.api_key, transport=sim)
    with pytest.raises(HttpError) as exc:
        client.ai_systems()
    assert exc.value.status == 403
    sim.ai_readable = True
    sim.ai_systems.append({"id": 99, "code": "kötü kod!", "name": "Geçersiz", "lifecycle": "pilot",
                           "risk_class": "minimal"})
    got = {r["code"]: r for r in client.ai_systems()}
    assert set(got) == {"YZS-0003", "YZS-0004", "YZS-0007"}
    assert got["YZS-0003"] == {"code": "YZS-0003", "name": "Evren kurum asistanı", "lifecycle": "production",
                               "risk_class": "limited", "review_date": "2027-06-01", "last_evaluated_on": "2026-12-01",
                               "human_oversight": True}
    assert got["YZS-0007"]["human_oversight"] is False and got["YZS-0007"]["review_date"] is None
