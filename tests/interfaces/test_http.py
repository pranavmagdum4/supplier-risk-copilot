"""API tests against the frozen sample run and temporary runs. No model calls."""

import json
import shutil

import pytest
from fastapi.testclient import TestClient

from supplier_risk import config
from supplier_risk.interfaces.http.app import app

SAMPLE = config.SAMPLE_RUN_ID


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def runs_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RUNS_DIR", tmp_path)
    return tmp_path


def test_list_runs_includes_sample_as_default(client):
    r = client.get("/api/runs")
    assert r.status_code == 200
    runs = {x["run_id"]: x for x in r.json()}
    s = runs[SAMPLE]
    assert s["is_default"] and s["is_sample"]
    assert s["as_of"] == "2026-11-30" and s["supplier_count"] == 8
    assert 0 < s["average_coverage"] < 1 and s["created_at"]
    assert s["rejected_records"] == 4 and s["failed_scopes"] == 0
    assert sum(x["is_default"] for x in runs.values()) == 1


def test_sample_is_served_when_runs_dir_is_empty_or_missing(client, runs_dir, monkeypatch):
    assert [x["run_id"] for x in client.get("/api/runs").json()] == [SAMPLE]
    monkeypatch.setattr(config, "RUNS_DIR", runs_dir / "does-not-exist")
    assert [x["run_id"] for x in client.get("/api/runs").json()] == [SAMPLE]
    assert client.get(f"/api/runs/{SAMPLE}").status_code == 200


def test_runs_dir_runs_are_listed_newest_first_and_bad_files_skipped(client, runs_dir):
    sample = json.loads(config.SAMPLE_RUN_PATH.read_text())
    newer = {**sample, "run_id": "newer", "created_at": "2026-12-01T00:00:00Z"}
    (runs_dir / "newer.json").write_text(json.dumps(newer))
    (runs_dir / "broken.json").write_text("{not json")
    ids = [x["run_id"] for x in client.get("/api/runs").json()]
    assert ids == ["newer", SAMPLE]


def test_default_falls_back_to_newest_when_no_sample(client, runs_dir, monkeypatch):
    monkeypatch.setattr(config, "SAMPLE_RUN_PATH", runs_dir / "missing.json")
    shutil.copy(config.ROOT / "runs" / f"{SAMPLE}.json", runs_dir / "only.json")
    runs = client.get("/api/runs").json()
    assert [(x["run_id"], x["is_default"]) for x in runs] == [("only", True)]


def test_get_run_full_view(client):
    run = client.get(f"/api/runs/{SAMPLE}").json()
    assert run["run_id"] == SAMPLE and run["areas"] == ["Schedule", "Geopolitical", "Tariff", "Logistics"]
    assert {"suppliers", "ranking", "scores", "evidence", "brief", "stats", "models"} <= set(run)
    ranking = run["ranking"]
    assert [r["rank"] for r in ranking] == list(range(1, 9))
    first = ranking[0]
    assert first["supplier_id"] == "SUP-003" and first["unscored"] and first["band"] is None
    sup1 = next(r for r in ranking if r["supplier_id"] == "SUP-001")
    assert sup1["overall_score"] == 65.3 and sup1["band"] == "High" and sup1["item_category"] == "GPU servers"
    assert [a["area"] for a in sup1["areas"]] == run["areas"]
    states = {a["area"]: a["coverage_state"] for a in sup1["areas"]}
    assert states == {
        "Schedule": "scored",
        "Geopolitical": "scored",
        "Tariff": "insufficient",
        "Logistics": "insufficient",
    }
    assert sup1["top_driver"]["signal_id"] == "S2" and sup1["top_driver"]["source_label"] == "CSV"


def test_brief_has_top_three_with_engine_numbers_and_data_gaps(client):
    brief = client.get(f"/api/runs/{SAMPLE}").json()["brief"]
    risks = brief["top_risks"]
    assert [r["supplier_id"] for r in risks] == ["SUP-001", "SUP-008", "SUP-006"]
    assert risks[0]["overall_score"] == 65.3 and risks[0]["band"] == "High"
    assert all(r["why_it_matters"] and r["mitigation"] and r["owner_role"] for r in risks)
    assert brief["narrative_model"] == "gemini-3-flash-preview"
    assert brief["data_gaps"] and not any("**" in g for g in brief["data_gaps"])
    assert brief["data_gaps"][0].startswith("SUP-003 Klang Meridian Power")


def test_web_drivers_carry_domain_link_tier_dates_and_verification(client):
    run = client.get(f"/api/runs/{SAMPLE}").json()
    web = [r["top_driver"] for r in run["ranking"] if r["top_driver"] and r["top_driver"]["source_kind"] == "web"]
    assert web
    for d in web:
        assert d["source_label"] and "vertexaisearch" not in d["source_label"]
        assert d["source_url"].startswith("https://")
        assert d["source_tier"] in (1, 2, 3) and d["source_verified"] is True
        assert "evidence_date" in d and "effective_date" in d and "area_scored" in d


def test_supplier_detail_lists_every_signal_with_state_and_reason(client):
    d = client.get(f"/api/runs/{SAMPLE}/suppliers/SUP-001").json()
    assert d["supplier"]["supplier_name"] == "Formosa Lattice Compute" and d["row"]["rank"] == 2
    sig = {s["signal_id"]: s for s in d["signals"]}
    assert len(sig) == 11
    assert sig["S2"]["state"] == "known" and sig["S2"]["score"] == 95
    t1 = sig["T1"]
    assert t1["state"] == "rejected" and t1["reason"].startswith("rejected: T1 describes a standing rule")
    assert t1["records"] and t1["records"][0]["status"] == "rejected" and t1["records"][0]["rejection_reason"]
    assert sig["L2"]["state"] == "stale" and "older than 14 days" in sig["L2"]["reason"]
    assert sig["L1"]["state"] == "missing" and sig["L1"]["records"] == []
    issue_states = {s["state"] for s in d["issues"]}
    assert {"rejected", "stale", "missing"} <= issue_states and "known" not in issue_states
    assert any(e["status"] == "rejected" for e in d["evidence"])
    assert d["in_top_risks"] is True


def test_supplier_detail_shows_level_warning(client):
    d = client.get(f"/api/runs/{SAMPLE}/suppliers/SUP-007").json()
    l1 = next(e for e in d["evidence"] if e["signal_id"] == "L1")
    assert "severely congested" in l1["level_warning"]


def test_not_found_and_path_safety(client):
    assert client.get("/api/runs/nope").status_code == 404
    assert client.get(f"/api/runs/{SAMPLE}/suppliers/SUP-999").status_code == 404
    assert client.get("/api/runs/..%2F..%2Fetc%2Fpasswd").status_code == 404


def test_cors_allows_the_dashboard(client):
    r = client.get("/api/runs", headers={"Origin": "http://localhost:4200"})
    assert r.headers["access-control-allow-origin"] == "http://localhost:4200"
    r = client.get("/api/runs", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_api_never_calls_gemini(client, monkeypatch):
    from google.adk.models import Gemini

    async def boom(self, *a, **k):
        raise AssertionError("API called Gemini")
        yield  # pragma: no cover

    monkeypatch.setattr(Gemini, "generate_content_async", boom)
    for url in ("/api/runs", f"/api/runs/{SAMPLE}", f"/api/runs/{SAMPLE}/suppliers/SUP-003"):
        assert client.get(url).status_code == 200
