"""Dashboard payload, ENSO parsing, and the Ida record comparison."""

from __future__ import annotations

import csv
import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest

from dashboard.enso import assemble
from dashboard.enso import parse_discussion
from dashboard.enso import parse_oni
from dashboard.enso import parse_weekly
from dashboard.enso import refresh
from dashboard.ida_check import compare_places
from dashboard.roads import build_road_collection
from dashboard.summary import attach_facility_places
from dashboard.summary import build_summary

WEEKLY = """
                Nino1+2      Nino3        Nino34        Nino4
 Week          SST SSTA     SST SSTA     SST SSTA     SST SSTA
 02SEP1981     20.6-0.1     24.8-0.1     26.5-0.2     28.3-0.3
 28OCT2026     26.7 5.4     29.5 4.4     30.2 3.4     30.1 1.4
"""

ONI = """
 SEAS  YR   TOTAL   ANOM
  JAS 2026  29.12   2.16
"""

DISCUSSION = (
    "DIAGNOSTIC DISCUSSION issued by CLIMATE PREDICTION CENTER 8 October 2026 "
    "ENSO Alert System Status: El Niño Advisory Synopsis: El Niño continues to strengthen."
)


def test_glued_negative_anomaly_and_latest_week() -> None:
    row = parse_weekly(WEEKLY)
    assert row["week_centered"] == "2026-10-28"
    assert row["nino34_sst_c"] == 30.2
    assert row["nino34_anomaly_c"] == 3.4


def test_oni_row_has_no_phase() -> None:
    row = parse_oni(ONI)
    assert row["season"] == "JAS"
    assert row["year"] == 2026
    assert row["anomaly_c"] == 2.16
    assert row["phase_stated_in_file"] is False


def test_weekly_anomaly_does_not_set_the_phase() -> None:
    assert parse_discussion("Niño-3.4 anomaly is +3.4 C and no alert line is present.") is None
    record = assemble(WEEKLY, ONI, "no status here", fetched_at_utc="2026-11-02T00:00:00Z")
    assert record["official_phase"] is None
    assert record["weekly"]["nino34_anomaly_c"] == 3.4
    assert record["enso_scales_depths"] is False
    stated = assemble(WEEKLY, ONI, DISCUSSION, fetched_at_utc="2026-11-02T00:00:00Z")
    assert stated["official_phase"]["status"] == "El Niño Advisory"
    assert stated["official_phase"]["classified_from_weekly_anomaly"] is False
    assert stated["official_phase"]["issued"] == "8 October 2026"


def test_failed_fetch_keeps_the_saved_observation(tmp_path: Path) -> None:
    cache = tmp_path / "enso_latest.json"
    cache.write_text(
        json.dumps({"fetched_at_utc": "2026-01-15T00:00:00Z", "ok": True, "weekly": {"nino34_anomaly_c": 0.2}}),
        encoding="utf-8",
    )

    def boom(_url: str) -> str:
        raise OSError("NOAA unreachable")

    saved = refresh(cache, fetch=boom)
    assert saved["using_saved_observation"] is True
    assert saved["fetched_at_utc"] == "2026-01-15T00:00:00Z"
    assert saved["weekly"]["nino34_anomaly_c"] == 0.2
    assert saved["hurricane_ida_depth"] is False


def test_summary_keeps_the_two_stages_separate(project_root: Path) -> None:
    stats = json.loads((project_root / "data" / "processed" / "accessibility_stats.json").read_text())
    summary = build_summary(stats)
    assert summary["hurricane_ida_depth"] is False
    assert summary["interpolated"] is False
    assert summary["enso_scales_depths"] is False
    assert summary["event_time"] is None
    by_id = {stage["id"]: stage for stage in summary["stages"]}
    assert by_id["0.25"]["n_assumed_closed"] == 15
    assert by_id["0.25"]["n_still_open"] == 946
    low_routes = by_id["0.25"]["facility_routes"]
    assert low_routes
    assert all(item["plain"] == "still open" for item in low_routes)
    assert any(
        item["origin_role"] == "hospital" and item["destination_role"] == "fire_station"
        for item in low_routes
    )
    assert any(
        item["origin_role"] == "fire_station" and item["destination_role"] == "police"
        for item in low_routes
    )
    assert not any(
        item["origin_role"] == "school" and item["destination_role"] == "municipal"
        for item in low_routes
    )
    assert summary["facility_routes"]["computed_for_every_saved_mark"] is True
    assert "No route was added." in summary["facility_routes"]["note"]
    high_blocked = {
        (item["origin_role"], item["destination_role"])
        for item in by_id["2.00"]["facility_routes"]
        if item["plain"] == "blocked"
    }
    assert high_blocked == {
        ("hospital", "school"),
        ("hospital", "fire_station"),
        ("hospital", "police"),
        ("hospital", "municipal"),
    }
    assert by_id["2.00"]["n_still_open"] == 804
    assert by_id["1.00"]["n_assumed_closed"] == 33
    assert by_id["1.00"]["n_weak_components"] == 13
    assert by_id["1.00"]["hospital_disconnected"] is False
    assert by_id["2.00"]["n_assumed_closed"] == 90
    assert by_id["2.00"]["n_weak_components"] == 42
    assert by_id["2.00"]["hospital_disconnected"] is True
    assert summary["hospital"]["disconnects_only_at_2_00"] is True
    assert by_id["1.00"]["aadt_nearest_edge_assumed_closed"] == 0
    assert by_id["2.00"]["aadt_records"] == 39
    with pytest.raises(ValueError):
        build_summary({"hurricane_ida_depth": True})
    places = json.loads((project_root / "data" / "raw" / "osm_destinations_princeton.geojson").read_text(encoding="utf-8"))
    attach_facility_places(
        summary,
        [
            {
                "osm_id": feature["properties"]["osm_id"],
                "lon": feature["properties"]["lon"],
                "lat": feature["properties"]["lat"],
            }
            for feature in places["features"]
        ],
    )
    fire = next(
        item for item in by_id["0.25"]["facility_routes"]
        if item["origin_role"] == "hospital" and item["destination_role"] == "fire_station"
    )
    assert fire["origin_lat"] == pytest.approx(40.38834555, abs=1e-5)
    assert fire["destination_lat"] == pytest.approx(40.3601579, abs=1e-5)
    assert isinstance(fire["scenario_path_length_m"], float)
    blocked = next(
        item for item in by_id["2.00"]["facility_routes"]
        if item["origin_role"] == "hospital" and item["destination_role"] == "fire_station"
    )
    assert blocked["plain"] == "blocked"
    assert blocked["scenario_path_length_m"] is None
    assert blocked["origin_lon"] == pytest.approx(-74.653667, abs=1e-4)


def test_roads_are_not_marked_as_ida(project_root: Path) -> None:
    collection = build_road_collection(project_root / "data" / "processed" / "princeton_accessibility.geojson")
    assert len(collection["features"]) == 1298
    assert all(feature["properties"]["hurricane_ida_depth"] is False for feature in collection["features"])


def test_ida_marks_are_the_published_points(project_root: Path) -> None:
    csv_path = project_root / "data" / "raw" / "usgs_ida_nj_high_water_marks_2021.csv"
    rows = list(csv.DictReader(csv_path.read_text(encoding="utf-8-sig").splitlines()))
    layer = json.loads((project_root / "web" / "data" / "ida-hwm.geojson").read_text(encoding="utf-8"))
    assert layer["joined_to_roads"] is False
    assert layer["n"] == 139
    assert len(layer["features"]) == len(rows) == 139
    assert layer["height_above_ground_unit"] == "ft"
    published = {row["hwm_id"]: row for row in rows}
    for feature in layer["features"]:
        row = published[feature["properties"]["hwm_id"]]
        lon, lat = feature["geometry"]["coordinates"]
        assert lon == float(row["longitude_dd"])
        assert lat == float(row["latitude_dd"])
        raw_height = row["height_above_gnd"].strip()
        expected = float(raw_height) if raw_height else None
        assert feature["properties"]["height_above_ground_ft"] == expected
        assert "road" not in feature["properties"]
    beden = next(feature for feature in layer["features"] if feature["properties"]["hwm_id"] == "41420")
    assert beden["properties"]["waterbody"] == "Beden Brook"
    assert beden["properties"]["height_above_ground_ft"] == 7.3


def test_unverified_place_is_not_scored() -> None:
    places = [
        {
            "place_id": "missing",
            "title": "Nowhere Road",
            "names": ["Nowhere Road"],
            "verification": "unverified",
            "claims": [],
        }
    ]
    roads = [
        {
            "name": "Quaker Road",
            "routing_status_stage_1_00": "assumed_closed",
            "routing_status_stage_2_00": "assumed_closed",
            "length_m_at_or_above_0_30_stage_1_00": 10,
            "length_m_at_or_above_0_30_stage_2_00": 10,
        }
    ]
    result = compare_places(places, roads)
    assert result["validated"] is False
    assert result["hurricane_ida_depth"] is False
    assert "precision" not in result
    assert "recall" not in result
    assert result["places"][0]["verification"] == "unverified"
    assert result["places"][0]["qualitative"].startswith("Unverified.")


def test_saved_ida_comparison_is_not_a_validation(project_root: Path) -> None:
    path = project_root / "data" / "processed" / "ida_record_comparison.json"
    if not path.is_file():
        pytest.skip("validate_ida.py has not been run")
    result = json.loads(path.read_text())
    assert result["validated"] is False
    assert result["hurricane_ida_depth"] is False
    assert "precision" not in result
    assert "recall" not in result
    titles = [place["title"] for place in result["places"]]
    assert "Quaker Road" in titles
    assert "Stony Brook crossings" in titles


def test_facility_connections_match_saved_csv(project_root: Path) -> None:
    rows = list(csv.DictReader((project_root / "outputs/tables/accessibility_od_pairs.csv").open(encoding="utf-8")))
    payload = json.loads((project_root / "web/data/facility-connections.json").read_text(encoding="utf-8"))
    unique = []
    for row in rows:
        pair = (row["origin"], row["destination"])
        if pair not in unique:
            unique.append(pair)
    assert [(item["origin"], item["destination"]) for item in payload["pairs"]] == unique
    assert len(unique) == 10
    for row in rows:
        stage = f"{float(row['stage_above_channel_dem_m']):.2f}"
        index = unique.index((row["origin"], row["destination"]))
        assert payload["stages"][stage][index] == row["scenario_status"]
    disrupted = {
        stage: sum(status == "disconnected" for status in statuses)
        for stage, statuses in payload["stages"].items()
    }
    assert disrupted == {
        "0.00": 0,
        "0.25": 0,
        "0.50": 0,
        "0.75": 0,
        "1.00": 0,
        "1.25": 0,
        "1.50": 0,
        "1.75": 0,
        "2.00": 4,
    }
    hospital = "Princeton House Behavioral Health"
    blocked = [payload["pairs"][index]["origin"] for index, status in enumerate(payload["stages"]["2.00"]) if status == "disconnected"]
    assert blocked == [hospital, hospital, hospital, hospital]
    saved = json.loads((project_root / "data" / "raw" / "osm_destinations_princeton.geojson").read_text(encoding="utf-8"))
    by_id = {int(feature["properties"]["osm_id"]): feature["properties"] for feature in saved["features"]}
    used = {}
    for row in rows:
        used[int(row["origin_osm_id"])] = row["origin"]
        used[int(row["destination_osm_id"])] = row["destination"]
    assert set(payload["places"]) == set(used.values())
    for osm_id, name in used.items():
        place = payload["places"][name]
        assert place["osm_id"] == osm_id
        assert place["lat"] == pytest.approx(by_id[osm_id]["lat"])
        assert place["lon"] == pytest.approx(by_id[osm_id]["lon"])


def test_server_serves_the_scenario_summary(settings: dict, project_root: Path) -> None:
    from test_placeholders import _load

    dashboard = _load("dashboard.py")
    context = dashboard.build_context(settings)
    handler = dashboard.make_handler(context)
    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        connection = HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        connection.request("GET", "/api/summary")
        response = connection.getresponse()
        body = json.loads(response.read().decode("utf-8"))
        assert response.status == 200
        assert body["hurricane_ida_depth"] is False
        assert body["interpolated"] is False
        assert [stage["id"] for stage in body["stages"]] == [
            "0.00", "0.25", "0.50", "0.75", "1.00", "1.25", "1.50", "1.75", "2.00",
        ]
        wet = {stage["id"]: stage["wet_piece_length_m"] for stage in body["stages"]}
        assert wet["0.50"] == pytest.approx(4775.748, abs=0.05)
        assert wet["1.00"] == pytest.approx(8306.970, abs=0.05)
        assert wet["1.50"] == pytest.approx(13202.237, abs=0.05)
        assert wet["2.00"] == pytest.approx(19159.784, abs=0.05)
        connection.request("GET", "/")
        page = connection.getresponse()
        html = page.read().decode("utf-8")
        assert page.status == 200
        assert "An interactive spatial modeling tool for assessing road network vulnerability under varying flood conditions and informing emergency response and infrastructure planning." in html
        assert "Each mark is a chosen rise already computed, not Hurricane Ida's flood and not a forecast." in html
        assert 'id="past-event"' not in html
        assert '<option value="ida">Hurricane Ida</option>' not in html
        assert "The rainfall increase is not estimated." not in html
        assert "El Niño and La Niña are climate context only. They do not change the rise or which roads close." not in html
        assert "Surveyed high-water marks outside Princeton, not Ida's flood on Princeton roads." not in html
        assert "CLIMATE CONTEXT" in html
        assert "Although our model does not directly account for these climate drivers" in html
        assert html.index('id="cost-line"') < html.index('id="climate-note"')
        assert html.index('id="climate-note"') < html.index("Sources")
        assert "What this is" not in html
        assert "Affected means assumed closed" not in html
        assert "Princeton Flood and Road Vulnerability Explorer" in html
        assert html.index("Municipality of Princeton, New Jersey") < html.index("Princeton Flood and Road Vulnerability Explorer")
        assert html.index("</header>") < html.index('id="limits"') < html.index('id="stage-slider"')
        assert "This page does not include soil porosity, buildings, or storm drains, because no published Princeton dataset gives a road depth from those. Depths compare the chosen rise with USGS 3DEP bare-earth elevation only." in html
        assert "Flood scenario" in html
        assert "Water-Surface Rise" in html
        assert "Select a water-surface rise relative to local stream elevations." in html
        assert "Road length inundated ≥ 0.30 m" in html
        assert "Road network closed" in html
        assert "How high the water is set" not in html
        assert 'id="directions"' in html
        assert 'id="route-go"' in html
        assert "Flood-Aware Route Planning" in html
        assert "Enter a road name or select a location directly on the map to identify a route that avoids modeled road closures." in html
        assert "Starting Location" in html
        assert "Calculate route" in html
        assert "Use my location" in html
        assert "Avoids modeled road closures under the selected flood scenario." in html
        assert "For scenario-based planning only. Actual road conditions may differ." in html
        assert "5.27 km" not in html
        assert "Andrews Lane" not in html
        assert "Affected roads are left out." not in html
        assert "Click in Start or Destination, then click an open road." not in html
        assert 'id="route-pick"' in html
        assert 'aria-pressed="false"' in html
        assert "Choose a route on the map" in html
        assert html.index('id="directions"') < html.index('id="map-wrap"')
        assert "Road Network Status" in html
        assert "Explore road availability under the selected flood scenario." in html
        assert "Modeled road closures" in html
        assert "15 Closed road segments" in html
        assert "Excluded from route calculations." in html
        assert 'placeholder="Search closed roads"' in html
        assert "View closed roads" in html
        assert "Modeled open roads" in html
        assert "946 Open road segments" in html
        assert "Available for route calculations." in html
        assert 'placeholder="Search open roads"' in html
        assert "View open roads" in html
        assert "Where not to go" not in html
        assert "Which roads stay open" not in html
        assert "Critical Infrastructure Accessibility" in html
        assert "Evaluate connectivity between critical facilities under the selected flood scenario. Routes are precomputed for water-surface rises from 0 to 2.0 m in 0.25 m increments." in html
        assert "10 / 10 Connections maintained" in html
        assert "0 Connections disrupted" in html
        assert "Facility connection" in html
        assert "Behavioral Health → High School" in html
        assert "Police Department → Municipal Building" in html
        assert "Connectivity is based on modeled road availability, not verified real-time conditions." in html
        assert html.index("Water-Surface Rise") < html.index("Road Network Status") < html.index("Flood-Aware Route Planning") < html.index("Critical Infrastructure Accessibility")
        assert html.index("Critical Infrastructure Accessibility") < html.index("CLIMATE CONTEXT")
        assert "Hospital, fire, and police" not in html
        static = json.loads((project_root / "web" / "data" / "summary.json").read_text(encoding="utf-8"))
        static_row = next(item for item in static["stages"] if item["id"] == "0.25")
        assert static["hurricane_ida_depth"] is False
        assert static["interpolated"] is False
        assert static["enso_scales_depths"] is False
        assert static_row["n_assumed_closed"] == 15
        assert static_row["n_still_open"] == 946
        closed_at_two = next(item for item in static["stages"] if item["id"] == "2.00")
        assert closed_at_two["n_assumed_closed"] == 90
        assert 'href="styles.css"' in html
        assert 'class="warning-split"' in html
        assert html.index("Road Network Status") < html.index('id="map-wrap"')
        assert html.index("Critical Infrastructure Accessibility") < html.index('id="map-wrap"')
        css = (project_root / "web" / "styles.css").read_text(encoding="utf-8")
        assert "position: sticky" in css
        assert "grid-template-columns: 1fr" in css
        assert 'value="0.25"' in html
        assert 'id="stage-slider"' in html
        assert 'step="0.25"' in html
        assert "Chosen rise" not in html
        assert "Which roads are affected" not in html
        assert "centerlines are affected. Do not use them." not in html
        assert "text-transform: none" in css
        assert 'id="inundated-km"' in html
        assert 'id="network-closed"' in html
        assert ">3.11 km<" in html
        assert ">1.4%<" in html
        assert 'id="fema-toggle"' in html
        assert 'id="fema-toggle" type="checkbox" checked' not in html
        assert "Regulatory flood zones" in html
        assert "A zone does not change the road depth." in html
        assert 'id="open-fold"' in html
        assert 'id="map-blurb"' in html
        assert 'id="avoid-query"' in html
        assert 'id="open-query"' in html
        assert 'id="share-line"' in html
        assert html.index('id="share-line"') < html.index("Sources")
        assert "Damage cost is not estimated." in html
        assert "Mckenna Crocker and Annie Huettel." in html
        assert "USGS 3DEP" in html
        assert "More detail" not in html
        assert "Flood statistics" not in html
        assert 'id="reports-toggle"' not in html
        assert 'id="enso-panel"' not in html
        assert html.count('type="range"') == 1
        script = (project_root / "web" / "app.js").read_text(encoding="utf-8")
        assert "data/summary.json" in script
        assert "nearestStageId" in script
        assert "function showScenarioSummary" in script
        assert 'setStage("0.25")' in script
        assert "setStage(nearestStageId(slider.value))" in script
        assert "Affected / do not use" in script
        assert "still open" in script
        assert "function showCriticalConnections" in script
        assert 'status === "disconnected"' in script
        assert "data/facility-connections.json" in script
        assert "function segmentLine" in script
        assert 'segmentLine(row.n_assumed_closed, "Closed")' in script
        assert 'segmentLine(row.n_still_open, "Open")' in script
        assert "function inundatedKm" in script
        assert "function closedPercent" in script
        assert 'exposure_status === "scenario_depth"' in script
        assert "m of this road has water at or above 0.30 m at this rise" in script
        assert "function keepSavedRise" not in script
        assert "function showHighWaterMark" not in script
        assert "data/ida-hwm.geojson" not in script
        assert "function focusNamedRoad" in script
        assert "function focusFacilityPlace" in script
        assert "function focusFacilityRoute" not in script
        assert "function shortestOpenPath" in script
        assert "function placeClickedRoad" in script
        assert "function turnSentence" in script
        assert 'join(" → ")' in script
        assert "function showRouteResult" in script
        assert "nearestOpenRoad(position.coords.longitude" in script
        assert "then turn onto " not in script
        assert 'id="route-turns"' in html
        assert "function setRoutePick" in script
        assert "map.dragging.disable()" in script
        assert 'active.id === "route-start"' in script
        assert "routePickOn" in script
        assert "Click the map again for a destination." in script
        assert "zoomAnimation: false" in script
        assert "animate: false" in script
        assert "No open path between those points at this rise." in script
        assert "A passenger car can still pass." in script
        assert "Do not drive a passenger car. Half the centerline is at or above 0.30 m." in script
        assert "normal car" not in script
        assert "Pedestrians are not scored separately." not in script
        assert "affected plus still open" in script
        assert "This does not change the road depth." in script
        assert "fillOpacity: 0" in script
        assert 'weight: 4.5' in script
        assert "Princeton boundary" in script
        connection.request("GET", "/api/fema")
        fema_response = connection.getresponse()
        fema = json.loads(fema_response.read().decode("utf-8"))
        assert fema_response.status == 200
        assert fema["hurricane_ida_depth"] is False
        assert fema["zone_depth_assigned"] is False
        assert fema["effective_date"] == "2016-07-20"
        assert fema["regulatory_water_surface"]["value"] == 65.5
        assert fema["regulatory_water_surface"]["not_a_deck_elevation"] is True
        connection.request("GET", "/api/roads.geojson")
        roads = json.loads(connection.getresponse().read().decode("utf-8"))
        assert all(feature["properties"]["fema_zone_depth_m"] is None for feature in roads["features"])
        connection.request("GET", "/api/observed-reports.geojson")
        reports_response = connection.getresponse()
        reports = json.loads(reports_response.read().decode("utf-8"))
        assert reports_response.status == 200
        assert reports["default_visible"] is False
        assert reports["is_model_depth"] is False
        assert reports["scenario_depth_assigned"] is False
        assert all(feature["properties"]["scenario_depth_m"] is None for feature in reports["features"])
        connection.request("GET", "/api/name-check")
        check_response = connection.getresponse()
        check = json.loads(check_response.read().decode("utf-8"))
        assert check_response.status == 200
        assert check["validated"] is False
        assert check["depths_recomputed"] is False
        assert "precision" not in check
        assert "recall" not in check
        assert [row["road"] for row in check["rows"]][1] == "Mercer Road"
        assert check["rows"][1]["plus_2_00"] == "captured"
        assert check["rows"][1]["captured_of"] == "2 of 14"
        connection.request("GET", "/api/enso")
        enso_response = connection.getresponse()
        enso = json.loads(enso_response.read().decode("utf-8"))
        assert enso_response.status == 200
        assert enso["enso_scales_depths"] is False
        assert enso["weekly"]["nino34_anomaly_c"] == 3.4
        assert enso["weekly"]["week_centered"] == "2026-10-28"
        assert enso["oni"]["anomaly_c"] == 2.16
        assert enso["oni"]["season"] == "JAS"
        assert enso["oni"]["year"] == 2026
        assert enso["official_phase"]["status"] == "El Niño Advisory"
        assert enso["official_phase"]["issued"] == "8 October 2026"
        assert enso["official_phase"]["classified_from_weekly_anomaly"] is False
    finally:
        server.shutdown()
        server.server_close()
