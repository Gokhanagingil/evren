"""Ad ve IP çakışma denetimi (A1.8, ADR-0064): girdi doğrulama, kimlik motoruyla aynı normalleştirme, durum önceliği,
görülemeyen CI'ın sızmaması, IP için dürüst cümle."""
from __future__ import annotations

import pytest

from evren_core.name_check import (
    Hit,
    NameCheckError,
    Sighting,
    ci_state,
    evaluate,
    lookup_keys,
    parse,
    sighting_matches,
    sighting_patterns,
)


def test_inputs_are_normalized_like_the_identity_engine():
    probes = parse(["CORP\\ANK_WEB_01", "ank-db-02.Corp.Local."], ["10.20.0.5"])
    assert probes[0].keys == {"name": "ank-web-01"} and probes[0].normalized == "ank-web-01"
    assert probes[1].keys == {"name": "ank-db-02", "fqdn": "ank-db-02.corp.local"}
    assert probes[2].kind == "ip" and probes[2].keys == {"ip": "10.20.0.5"}
    types, values = lookup_keys(probes)
    assert sorted(zip(types, values, strict=True)) == [("fqdn", "ank-db-02.corp.local"), ("ip", "10.20.0.5"),
                                                       ("name", "ank-db-02"), ("name", "ank-web-01")]


@pytest.mark.parametrize(("names", "ips"), [
    ([], []), (["10.1.1.1"], []), (["localhost"], []), ([""], []), (["a" * 300], []),
    ([], ["127.0.0.1"]), ([], ["999.1.1.1"]), ([], ["169.254.1.1"]), ([f"s{i}" for i in range(6)], []),
])
def test_invalid_inputs_are_rejected_without_echoing_the_value(names, ips):
    with pytest.raises(NameCheckError) as exc:
        parse(names, ips)
    text = str(exc.value)
    assert "localhost" not in text and "127.0.0.1" not in text and "999" not in text


def test_install_status_maps_to_states():
    assert ci_state(1, None) == "in_use" and ci_state("6", "") == "in_use"
    assert ci_state(4, None) == "reserved" and ci_state(2, None) == "reserved"
    assert ci_state(7, None) == "retired" and ci_state(1, "End of Life") == "retired"
    assert ci_state(None, None) == "in_use" and ci_state("x", None) == "in_use"


def test_status_priority_and_no_leak_of_unreadable_cis():
    [name] = parse(["ank-web-01.corp.local"], [])
    hits = [Hit(0, "fqdn", "a" * 32, "cmdb_ci_linux_server", "ANK-WEB-01", "retired", True),
            Hit(0, "name", "b" * 32, "cmdb_ci_win_server", "GIZLI-ANK-WEB-01", "in_use", False)]
    [res] = evaluate([name], hits, [])
    assert res["status"] == "in_use" and res["conflict"] and res["hidden"] == 1
    assert [m["sys_id"] for m in res["matches"]] == ["a" * 32]
    blob = repr(res)
    assert "b" * 32 not in blob and "GIZLI" not in blob and "cmdb_ci_win_server" not in blob
    assert "görme yetkiniz yok" in res["text"]


def test_reserved_seen_retired_and_free_sentences():
    probes = parse(["yeni-01", "kuyruk-01", "eski-01", "bos-01"], ["10.9.9.9"])
    hits = [Hit(0, "name", "c" * 32, "cmdb_ci_linux_server", "YENI-01", "reserved", True),
            Hit(2, "name", "d" * 32, "cmdb_ci_linux_server", "ESKI-01", "retired", True)]
    res = evaluate(probes, hits, [Sighting(1, "name", "Keşif"), Sighting(1, "name", "Keşif")])
    assert [r["status"] for r in res] == ["reserved", "seen", "retired", "free", "free"]
    assert [r["conflict"] for r in res] == [True, True, False, False, False]
    assert res[1]["seen_by"] == ["Keşif"] and "eşleştirme kuyruğunda" in res[1]["text"]
    assert "emekli" in res[2]["text"] and "kuyruğuna düşebilir" in res[2]["text"]
    assert "IP adres yönetimi değildir" in res[4]["text"]  # IP için "boş" ağda boş demek değildir


def test_short_name_only_match_is_called_out():
    [p] = parse(["web-01.a.local"], [])
    [res] = evaluate([p], [Hit(0, "name", "e" * 32, "cmdb_ci_linux_server", "web-01.b.local", "in_use", True)], [])
    assert "Kısa ad aynı, tam ad farklı" in res["text"] and res["matches"][0]["match_tr"] == "kısa ad"


def test_sightings_use_identity_normalization_and_patterns_are_a_superset():
    name, ip = parse(["ank-web-01"], ["10.1.2.3"])
    patterns, ips = sighting_patterns([name, ip])
    assert patterns == ["%ank_web_01%"] and ips == ["10.1.2.3"]
    assert sighting_matches(name, {"host_name": "ANK_WEB_01.corp.local"}) == "name"
    assert sighting_matches(name, {"name": "ank-web-011"}) is None           # kalıp tutar, kimlik tutmaz
    assert sighting_matches(ip, {"name": "x"}, {"ip_addresses": ["10.1.2.3"]}) == "ip"
    [fq] = parse(["ank-web-01.corp.local"], [])
    assert sighting_matches(fq, {"fqdn": "ANK-WEB-01.CORP.LOCAL"}) == "fqdn"
