"""Builds the map's place names and administrative borders from an OpenStreetMap extract.

Input: kazakhstan-latest.osm.pbf from https://download.geofabrik.de/asia/ (not kept in git).
Output (served by the backend as static files):
  static/data/places-kz.json      regions, districts, cities, towns, villages: name and label point
  static/data/boundaries-kz.json  simplified region (admin_level 4) and district (6) borders

Names prefer the Kazakh tag (name:kk) and fall back to name.
Map data © OpenStreetMap contributors, ODbL 1.0.

    ml/.venv/Scripts/python tools/build_places.py path/to/kazakhstan-latest.osm.pbf
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import osmium
from shapely import wkb
from shapely.geometry import mapping

OUT = Path(__file__).parent.parent / "backend" / "src" / "main" / "resources" / "static" / "data"
PLACE_TYPES = {"city": 0, "town": 1, "village": 2, "hamlet": 3}
ADMIN_LEVELS = {"4", "6"}
SIMPLIFY_DEG = {"4": 0.01, "6": 0.004}  # about 1 km and 400 m
COORD_DIGITS = 4


def label(tags) -> str | None:
    return tags.get("name:kk") or tags.get("name")


def rounded(geometry):
    def walk(value):
        if isinstance(value, (list, tuple)):
            if value and isinstance(value[0], float):
                return [round(v, COORD_DIGITS) for v in value]
            return [walk(v) for v in value]
        return value
    return walk(mapping(geometry)["coordinates"])


def main(pbf: Path) -> int:
    places, admin, borders = [], [], []
    factory = osmium.geom.WKBFactory()
    processor = (
        osmium.FileProcessor(str(pbf))
        .with_locations()
        .with_areas(osmium.filter.TagFilter(("boundary", "administrative")))
    )
    for obj in processor:
        if obj.is_node():
            place = obj.tags.get("place")
            name = label(obj.tags)
            if place in PLACE_TYPES and name:
                try:
                    population = int(obj.tags.get("population", "0").replace(" ", ""))
                except ValueError:
                    population = 0
                places.append([round(obj.location.lat, COORD_DIGITS), round(obj.location.lon, COORD_DIGITS),
                               PLACE_TYPES[place], name, population])
        elif obj.is_area() and obj.from_way() is False:
            level = obj.tags.get("admin_level")
            name = label(obj.tags)
            if level not in ADMIN_LEVELS or not name or obj.tags.get("boundary") != "administrative":
                continue
            try:
                shape = wkb.loads(factory.create_multipolygon(obj), hex=True)
            except (RuntimeError, ValueError):
                continue  # broken relation in the extract
            point = shape.representative_point()  # always inside the polygon
            if not (40 <= point.y <= 56 and 46 <= point.x <= 88):
                continue  # neighbouring countries' areas that cross the extract edge
            admin.append({"n": name, "l": int(level), "lat": round(point.y, COORD_DIGITS),
                          "lon": round(point.x, COORD_DIGITS)})
            simple = shape.simplify(SIMPLIFY_DEG[level], preserve_topology=True)
            borders.append({"type": "Feature", "properties": {"l": int(level)},
                            "geometry": {"type": simple.geom_type, "coordinates": rounded(simple)}})

    # Larger places first, so the map keeps them when labels collide.
    places.sort(key=lambda p: (p[2], -p[4]))
    OUT.mkdir(parents=True, exist_ok=True)
    meta = {"source": "© OpenStreetMap contributors (ODbL)", "built": date.today().isoformat()}
    (OUT / "places-kz.json").write_text(
        json.dumps({**meta, "admin": admin, "places": [p[:4] for p in places]}, ensure_ascii=False,
                   separators=(",", ":")), encoding="utf-8")
    (OUT / "boundaries-kz.json").write_text(
        json.dumps({"type": "FeatureCollection", **meta, "features": borders}, separators=(",", ":")),
        encoding="utf-8")
    counts = {name: sum(1 for p in places if p[2] == code) for name, code in PLACE_TYPES.items()}
    print(f"облыс: {sum(a['l'] == 4 for a in admin)}, аудан: {sum(a['l'] == 6 for a in admin)}, елді мекен: {counts}")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(Path(sys.argv[1])))
