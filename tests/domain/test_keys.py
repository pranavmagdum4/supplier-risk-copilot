"""Natural-grain key planning (domain/keys.py)."""

from supplier_risk.domain.keys import build_jobs
from tests.support.fakes import AS_OF, REF, load_orders, orders


def test_jobs_follow_each_signals_natural_grain():
    jobs = {j.scope: j for j in build_jobs(orders("SUP-001", "SUP-002"), AS_OF, REF)}  # both from Taiwan
    assert sorted(jobs) == [
        "country_item|Taiwan|GPU servers",
        "country_item|Taiwan|optical transceivers",
        "country|Taiwan",
        "lane|Taiwan → India",
        "lane|Taiwan → United States",
        "port|Kaohsiung",
        "port|Keelung",
        "tariff|847150|Taiwan|United States",
        "tariff|851762|Taiwan|India",
    ]
    g1 = jobs["country|Taiwan"]
    assert g1.signals == ("G1",) and g1.agent == "geo"
    assert [m.supplier_id for m in g1.orders] == ["SUP-001", "SUP-002"]
    assert jobs["lane|Taiwan → India"].signals == ("G3", "L2")
    assert jobs["lane|Taiwan → India"].agent == "logistics"
    assert jobs["tariff|851762|Taiwan|India"].signals == ("T1", "T2")
    assert "Signals for this run: T1, T2." in jobs["tariff|851762|Taiwan|India"].prompt


def test_all_eight_suppliers_run_counts():
    jobs = build_jobs(load_orders(), AS_OF, REF)
    per_grain: dict[str, int] = {}
    for j in jobs:
        per_grain[j.scope.split("|")[0]] = per_grain.get(j.scope.split("|")[0], 0) + 1
    assert per_grain == {"country": 7, "country_item": 8, "tariff": 8, "lane": 8, "port": 8}
    assert len(jobs) == 39
    assert sum(len(j.signals) for j in jobs) == 55  # (signal, key) scopes


def test_one_g1_job_serves_both_taiwan_suppliers():
    # One G1 search for Taiwan, though the suppliers differ in item, HS code, port and lane.
    assert sum(1 for j in build_jobs(orders("SUP-001", "SUP-002"), AS_OF, REF) if "G1" in j.signals) == 1


def _lane_job():
    return next(j for j in build_jobs(orders("SUP-002"), AS_OF, REF) if j.scope == "lane|Taiwan → India")


def test_lane_terms_come_from_the_route_table():
    lane = _lane_job()
    for place in [
        "Keelung",
        "Kaohsiung",
        "Taiwan Strait",
        "South China Sea",
        "Singapore",
        "Strait of Malacca",
        "Bay of Bengal",
        "Chennai",
        "Nhava Sheva",
        "India",
        "Taiwanese",
    ]:
        assert place in lane.terms
    for off_route in ["Red Sea", "Suez", "Suez Canal", "Strait of Hormuz", "Hormuz", "Black Sea", "Panama Canal"]:
        assert off_route not in lane.terms


def test_route_table_covers_every_sample_lane():
    routes = REF.lanes.routes()
    lanes = {(r.supplier.origin_country, r.order.destination_country) for r in load_orders()}
    assert len(lanes) == 8 and lanes <= set(routes)
    ports = {(r.supplier.origin_country, r.order.destination_country): r.supplier.origin_port for r in load_orders()}
    for (origin, dest), places in routes.items():
        assert origin in places and dest in places and ports[(origin, dest)] in places
        assert not {"Red Sea", "Suez Canal", "Strait of Hormuz"} & set(places)


def test_unknown_lane_falls_back_to_endpoints_and_ports():
    so = orders("SUP-002")[0]
    so = so.model_copy(
        update={"supplier": so.supplier.model_copy(update={"origin_country": "Atlantis", "origin_port": "Poseidonia"})}
    )
    lane = next(j for j in build_jobs([so], AS_OF, REF) if j.scope.startswith("lane|"))
    assert lane.terms[:2] == ["Atlantis", "Poseidonia"] and "India" in lane.terms
