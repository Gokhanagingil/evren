"""Test ortamı referans dosyası (F1-44): CSV → ServiceNow biçimi → ServiceNow bağlayıcısı (simülatörle) → referans
kayıtları. Adla verilen başvurular sys_id'ye çözülür; tanınmayan sütun, boş ad, tekrar ve bulunamayan başvuru
reddedilir. Üretimde ``--simulate`` reddedilir. Veriler sentetiktir."""
from __future__ import annotations

import secrets
import sys
from pathlib import Path

import pytest

from evren_core.connectors.gateway import DryRunGateway
from evren_core.connectors.http import HttpClient
from evren_core.connectors.runtime import ConnectorRunner, load_mappings
from evren_core.connectors.sources.servicenow import ServiceNowClient, ServiceNowSimulator
from evren_core.reference import coerce_reference

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tools"))
import connector_run  # noqa: E402
import testenv_reference as trf  # noqa: E402

sys.path.remove(str(REPO / "tools"))


def _write(d: Path, name: str, text: str) -> None:
    (d / name).write_text(text, encoding="utf-8")


@pytest.fixture
def csv_dir(tmp_path):
    src = tmp_path / "girdi"
    src.mkdir()
    _write(src, "core_company.csv", "name;customer;parent\nÖrnek Holding A.Ş.;false;\nÖrnek Müşteri A.Ş.;true;ÖRNEK HOLDING\n")
    _write(src, "cmn_department.csv", "name,company\nAltyapı,Örnek Holding\n")
    _write(src, "sys_user.csv", "user_name;name;department;company\nayse@ornek.local;Ayşe;Altyapı;Örnek Holding A.Ş.\n")
    _write(src, "sys_user_group.csv", "name;manager;email\nLinux Ekibi;AYSE@ornek.local;linux@ornek.local\n")
    _write(src, "sys_user_grmember.csv", "group;user\nlinux ekibi;ayse@ornek.local\n")
    return src


def test_csv_becomes_servicenow_reference_records(csv_dir, tmp_path):
    out = tmp_path / "cikti"
    assert trf.main(["--in", str(csv_dir), "--out", str(out)]) == 0
    doc = __import__("json").loads((out / "tables.json").read_text(encoding="utf-8"))
    t = doc["tables"]
    holding = t["core_company"][0]["sys_id"]
    assert t["core_company"][1]["parent"] == holding                       # şirket adı anahtarıyla çözüldü
    assert t["sys_user"][0]["department"] == t["cmn_department"][0]["sys_id"]
    assert t["sys_user_group"][0]["manager"] == t["sys_user"][0]["sys_id"]  # kullanıcı adı büyük/küçük harf duyarsız
    assert t["cmdb_ci_server"] == [] and t["cmn_location"] == []             # konum Evren'de; CI dosyadan gelmez
    assert trf.sys_id_for("sys_user", "ayse@ornek.local") == t["sys_user"][0]["sys_id"]  # kararlı
    # ServiceNow bağlayıcısı bu klasörü kaynak yerine okur; kayıtlar referans tablolarına uyar
    pw = secrets.token_hex(8)
    client = ServiceNowClient(HttpClient("https://sn.test", transport=ServiceNowSimulator.from_dir(out),
                                         auth_header=HttpClient.basic("u", pw), retries=0))
    gw = DryRunGateway(tmp_path / "o.jsonl")
    report = ConnectorRunner(client, load_mappings(REPO / "connectors" / "servicenow_cmdb", "ServiceNow"), gw).run()
    assert report.completed and report.by_class == {"core_company": 2, "cmn_department": 1, "sys_user": 1,
                                                    "sys_user_group": 1, "sys_user_grmember": 1}
    import json
    for line in (tmp_path / "o.jsonl").read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        coerce_reference(rec["class_hint"], rec["source_key"], rec["attributes"])


@pytest.mark.parametrize(("name", "text", "fragment"), [
    ("sys_user_group.csv", "name;password\nX;y\n", "tanınmayan sütunlar"),
    ("sys_user_group.csv", "name\n\n;\n", "boş"),
    ("core_company.csv", "name\nArçelik A.Ş.\nARCELIK\n", "ikinci kez"),
    ("cmn_department.csv", "name;company\nAğ;Olmayan Şirket\n", "bulunamadı"),
])
def test_bad_rows_are_rejected_without_echoing_values(tmp_path, name, text, fragment):
    src = tmp_path / "g"
    src.mkdir()
    _write(src, name, text)
    with pytest.raises(trf.FileError, match=fragment) as exc:
        trf.build(src)
    assert "Olmayan" not in str(exc.value) and "Arçelik" not in str(exc.value)
    empty = tmp_path / "bos"
    empty.mkdir()
    assert trf.main(["--in", str(empty), "--out", str(tmp_path / "x")]) == 2


def test_simulate_is_refused_in_production(tmp_path, capsys):
    rc = connector_run.main(["--connector", "servicenow", "--simulate", str(tmp_path), "--dry-run"],
                            env={"EVREN_ENV": "production"})
    assert rc != 0 and "üretimde" in capsys.readouterr().err


@pytest.mark.skipif(__import__("os").environ.get("EVREN_TEST_PG") != "1", reason="EVREN_TEST_PG=1 gerekir")
def test_apply_writes_reference_rows_through_the_reconciler(csv_dir):
    """Alım geçidi olmayan test sunucusu: kayıtlar uzlaştırıcı rolüyle aynı yoldan işlenir (delta; geri alınır)."""
    import psycopg

    doc = trf.build(csv_dir)
    with psycopg.connect(autocommit=True) as conn, conn.transaction(force_rollback=True):
        report = trf.apply(doc, conn)
        assert report.completed and report.sent == 6
        conn.execute("RESET ROLE")
        user = conn.execute("SELECT u.source, c.name FROM ref.sys_user u JOIN ref.core_company c ON c.sys_id = u.company "
                            "WHERE u.user_name = 'ayse@ornek.local'").fetchone()
        assert user == ("servicenow", "Örnek Holding A.Ş.")
        assert conn.execute("SELECT mode FROM ingest.source_run WHERE run_id = %s", (report.run_id,)).fetchone() == (
            "delta",)
