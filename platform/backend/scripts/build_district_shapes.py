"""Build app/constants/district_shapes_2011.json from DataMeet's Census 2011
district boundaries (https://github.com/datameet/maps, Districts/Census_2011,
CC BY 2.5 India), for the report's district maps.

    venv/bin/python scripts/build_district_shapes.py <folder holding 2011_Dist.shp/.dbf>

Each district is joined to the district master by its Census state + district
code (the same codes `district_crosswalk.tsv` uses) when the names agree, else
by name within the state (the master renumbered Andhra Pradesh and Telangana), simplified to about half a
kilometre and rounded to 3 decimals, so the whole of India stays small. Pure
Python: no GIS library needed.
"""
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.constants import district_crosswalk  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "app/constants/district_shapes_2011.json"
TOLERANCE = 0.005  # degrees, about 0.5 km
MIN_RING_SPAN = 0.02  # drop islets smaller than about 2 km across


def read_dbf(path: Path) -> list[dict]:
    data = path.read_bytes()
    count, header_len, record_len = struct.unpack("<IHH", data[4:12])
    fields = []
    for i in range(32, header_len - 1, 32):
        fields.append((data[i:i + 11].split(b"\0")[0].decode(), data[i + 16]))
    rows = []
    for r in range(count):
        record = data[header_len + r * record_len: header_len + (r + 1) * record_len]
        pos, row = 1, {}
        for name, length in fields:
            row[name] = record[pos:pos + length].decode("latin1").strip()
            pos += length
        rows.append(row)
    return rows


def read_shp(path: Path) -> list[list[list[tuple[float, float]]]]:
    """Every record's rings (polygon types 5, 15, 25)."""
    data = path.read_bytes()
    pos, shapes = 100, []
    while pos < len(data):
        _, words = struct.unpack(">II", data[pos:pos + 8])
        content = data[pos + 8: pos + 8 + words * 2]
        pos += 8 + words * 2
        kind = struct.unpack("<i", content[:4])[0]
        if kind == 0:
            shapes.append([])
            continue
        if kind not in (5, 15, 25):
            raise ValueError(f"not a polygon shapefile (shape type {kind})")
        parts, points = struct.unpack("<ii", content[36:44])
        starts = list(struct.unpack(f"<{parts}i", content[44:44 + 4 * parts])) + [points]
        base = 44 + 4 * parts
        xy = struct.unpack(f"<{2 * points}d", content[base:base + 16 * points])
        pts = list(zip(xy[0::2], xy[1::2]))
        shapes.append([pts[starts[i]:starts[i + 1]] for i in range(parts)])
    return shapes


def simplify(points: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    """Douglas-Peucker, iterative."""
    if len(points) < 4:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = points[a], points[b]
        dx, dy = x2 - x1, y2 - y1
        norm = (dx * dx + dy * dy) ** 0.5
        best, index = 0.0, None
        for i in range(a + 1, b):
            x, y = points[i]
            d = abs(dy * x - dx * y + x2 * y1 - y2 * x1) / norm if norm else ((x - x1) ** 2 + (y - y1) ** 2) ** 0.5
            if d > best:
                best, index = d, i
        if index is not None and best > tol:
            keep[index] = True
            stack += [(a, index), (index, b)]
    return [p for p, k in zip(points, keep) if k]


def main(folder: Path) -> None:
    rows, shapes = read_dbf(folder / "2011_Dist.dbf"), read_shp(folder / "2011_Dist.shp")
    master = {(e["state_id"], e["district_id"]): e for _, e in district_crosswalk._all_entries()}
    out, missing = {}, []
    for row, rings in zip(rows, shapes):
        entry = master.get((int(row["ST_CEN_CD"] or 0), int(row["DT_CEN_CD"] or 0)))
        if entry is None or (district_crosswalk.lookup_district(row["ST_NM"], row["DISTRICT"]) or entry) != entry:
            # Codes differ from the master here: match the name (Telangana was part of
            # Andhra Pradesh in 2011).
            entry = (district_crosswalk.lookup_district(row["ST_NM"], row["DISTRICT"])
                     or (district_crosswalk.lookup_district("Telangana", row["DISTRICT"])
                         if row["ST_NM"] == "Andhra Pradesh" else None))
        if entry is None:
            missing.append(f"{row['DISTRICT']} ({row['ST_NM']})")
            continue
        kept = []
        for ring in rings:
            xs, ys = [p[0] for p in ring], [p[1] for p in ring]
            if max(max(xs) - min(xs), max(ys) - min(ys)) < MIN_RING_SPAN:
                continue
            small = [[round(x, 3), round(y, 3)] for x, y in simplify(ring, TOLERANCE)]
            if len(small) >= 4:
                kept.append(small)
        if kept:
            out.setdefault(f"{entry['state_id']}-{entry['district_id']}", []).extend(kept)
    OUT.write_text(json.dumps({
        "source": "DataMeet India district boundaries, Census 2011 (github.com/datameet/maps), CC BY 2.5 India",
        "districts": out}, separators=(",", ":")))
    print(f"{len(out)} districts written to {OUT} ({OUT.stat().st_size // 1024} KB)")
    if missing:
        print(f"{len(missing)} not in the district master: {', '.join(missing)}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
