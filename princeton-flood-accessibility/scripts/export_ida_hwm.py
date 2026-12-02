"""Copy the USGS Ida high-water marks into the static map layer.

The points stay observations. This script does not assign a mark to a road
and does not change a saved rise.
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "data" / "raw" / "usgs_ida_nj_high_water_marks_2021.csv"
WEB_LAYER = ROOT / "web" / "data" / "ida-hwm.geojson"
HEIGHT_UNIT = "ft"
HEIGHT_UNIT_NOTE = "USGS data dictionary: Distance from HWM down to ground surface in feet."


def _number(value: str):
    text = (value or "").strip()
    if not text:
        return None
    return float(text)


def build_layer(csv_path: Path) -> dict:
    payload = csv_path.read_bytes()
    rows = list(csv.DictReader(payload.decode("utf-8-sig").splitlines()))
    features = []
    for row in rows:
        lat = _number(row.get("latitude_dd", ""))
        lon = _number(row.get("longitude_dd", ""))
        if lat is None or lon is None:
            raise ValueError(f"USGS row {row.get('hwm_id')} has no published coordinate.")
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": {
                    "hwm_id": row.get("hwm_id", ""),
                    "site": row.get("siteDescription", ""),
                    "waterbody": row.get("waterbody", ""),
                    "county": row.get("countyName", ""),
                    "label": row.get("hwm_label", ""),
                    "height_above_ground_ft": _number(row.get("height_above_gnd", "")),
                },
            }
        )
    return {
        "type": "FeatureCollection",
        "layer_label": "Surveyed high-water marks outside Princeton, not Ida's flood on Princeton roads.",
        "doi": "https://doi.org/10.5066/P9IWCH6T",
        "sciencebase": "https://www.sciencebase.gov/catalog/item/616872bbd34e65377001107e",
        "sha256": hashlib.sha256(payload).hexdigest(),
        "n": len(features),
        "joined_to_roads": False,
        "height_above_ground_unit": HEIGHT_UNIT,
        "height_unit_note": HEIGHT_UNIT_NOTE,
        "features": features,
    }


def write_layer(csv_path: Path, destination: Path = WEB_LAYER) -> Path:
    layer = build_layer(csv_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(layer, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return destination


def main() -> None:
    path = write_layer(CSV_PATH)
    print(f"Wrote {path}")


if __name__ == "__main__":
    main()
