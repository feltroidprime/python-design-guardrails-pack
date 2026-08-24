#!/usr/bin/env python3
"""Build a conservative, linear east-to-west Picos de Europa GPX pack.

The route deliberately uses recorded marked trails rather than inventing direct
high-mountain links. It is designed for Locus Map and keeps each walking day as
an independent GPX, plus an all-in-one GPX and a POI layer.
"""

from __future__ import annotations

import csv
import json
import math
import statistics
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache" / "picos-gpx"
OUT = ROOT / "dist" / "picos-west"
CACHE.mkdir(parents=True, exist_ok=True)
OUT.mkdir(parents=True, exist_ok=True)

SOURCE_REPO = "MiCuentaFrank/SenderLink"
SOURCE_COMMIT = "e62adde6cc2d84978aaf25baab793ee8fc4fb3e8"
SOURCE_DIR = "senderlink_api/rutas_gpx/parques_nacionales/Picos_de_Europa"
RAW_BASE = f"https://raw.githubusercontent.com/{SOURCE_REPO}/{SOURCE_COMMIT}/{SOURCE_DIR}"

SOURCE_FILES = {
    "pr21": "6-8-PRPNPE21-Vega_de_Urriellu.gpx",
    "gr202": "6-12-GR202-Ruta_de_la_Reconquista.gpx",
    "pr3": "6-4-PRPNPE3-Ruta_del_Cares.gpx",
    "pr11": "6-13-PRPNPE11-Panderruedas-Posada_de_Valdeon.gpx",
    "pr33": "6-321-PRPNPE33-Oseja_de_Sajambre-Panderruedas.gpx",
    "pr10": "6-16-PRPNPE10-Pueblos_de_Sajambre-Principal.gpx",
    "gr201": "6-21-GR201-Senda_del_Arcediano-Principal.gpx",
}

# Anchors are only used to slice recorded trail geometry. The actual GPX points
# in the output always come from the recorded routes, except the optional
# BRouter-generated exit connector from Amieva to the Precendi bus stop.
ANCHORS: dict[str, tuple[float, float]] = {
    "OVD": (43.5636, -6.0346),
    "Oviedo bus": (43.3660, -5.8545),
    "Cangas de Onis": (43.3500, -5.1290),
    "Arenas de Cabrales": (43.3031, -4.8179),
    "Sotres": (43.2328224, -4.7436905),
    "Pandebano": (43.2326, -4.7869),
    "Urriellu": (43.20276, -4.82135),
    "Bulnes": (43.2352, -4.8191),
    "Poncebos": (43.2586, -4.8305),
    "Cain": (43.2120, -4.9030),
    "Posada de Valdeon": (43.1516, -4.9217),
    "Panderruedas": (43.1268, -4.9967),
    "Oseja de Sajambre": (43.138056, -5.036667),
    "Soto de Sajambre": (43.16278, -5.03556),
    "Amieva": (43.2454684, -5.0731516),
    "Precendi bus": (43.2690, -5.1390),
}

EARTH_RADIUS_M = 6_371_008.8
GPX_NS = "http://www.topografix.com/GPX/1/1"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
ET.register_namespace("", GPX_NS)
ET.register_namespace("xsi", XSI_NS)


@dataclass(frozen=True)
class Point:
    lat: float
    lon: float
    ele: float | None = None
    time: str | None = None


@dataclass(frozen=True)
class Stage:
    number: int
    filename: str
    name: str
    description: str
    points: list[Point]
    source_names: tuple[str, ...]


@dataclass(frozen=True)
class Waypoint:
    name: str
    lat: float
    lon: float
    description: str
    kind: str
    symbol: str = "Flag, Blue"
    url: str | None = None


def q(tag: str) -> str:
    return f"{{{GPX_NS}}}{tag}"


def haversine(a: Point | tuple[float, float], b: Point | tuple[float, float]) -> float:
    if isinstance(a, Point):
        lat1, lon1 = a.lat, a.lon
    else:
        lat1, lon1 = a
    if isinstance(b, Point):
        lat2, lon2 = b.lat, b.lon
    else:
        lat2, lon2 = b
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    h = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))


def cumulative_distances(points: Sequence[Point]) -> list[float]:
    out = [0.0]
    for a, b in zip(points, points[1:]):
        out.append(out[-1] + haversine(a, b))
    return out


def track_distance(points: Sequence[Point]) -> float:
    return sum(haversine(a, b) for a, b in zip(points, points[1:]))


def download(url: str, destination: Path, attempts: int = 4) -> Path:
    if destination.exists() and destination.stat().st_size > 100:
        return destination
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "picos-gpx-builder/1.0"})
            with urllib.request.urlopen(request, timeout=60) as response:
                data = response.read()
            if len(data) < 100:
                raise RuntimeError(f"download too small ({len(data)} bytes): {url}")
            destination.write_bytes(data)
            return destination
        except Exception as exc:  # noqa: BLE001 - retry network failures in CI
            last_error = exc
            if attempt < attempts:
                time.sleep(attempt * 2)
    raise RuntimeError(f"failed to download {url}: {last_error}")


def source_url(filename: str) -> str:
    encoded = urllib.parse.quote(filename)
    return f"{RAW_BASE}/{encoded}"


def parse_point(element: ET.Element) -> Point:
    lat = float(element.attrib["lat"])
    lon = float(element.attrib["lon"])
    ele_node = element.find("{*}ele")
    time_node = element.find("{*}time")
    ele = float(ele_node.text) if ele_node is not None and ele_node.text else None
    timestamp = time_node.text if time_node is not None else None
    return Point(lat=lat, lon=lon, ele=ele, time=timestamp)


def parse_gpx(path: Path) -> list[list[Point]]:
    root = ET.parse(path).getroot()
    segments: list[list[Point]] = []
    for seg in root.findall(".//{*}trkseg"):
        points = [parse_point(node) for node in seg.findall("{*}trkpt")]
        if len(points) >= 2:
            segments.append(points)
    if segments:
        return segments
    for route in root.findall(".//{*}rte"):
        points = [parse_point(node) for node in route.findall("{*}rtept")]
        if len(points) >= 2:
            segments.append(points)
    if not segments:
        raise ValueError(f"no track or route points in {path}")
    return segments


def n_smallest_indices(points: Sequence[Point], anchor: tuple[float, float], count: int = 32) -> list[tuple[float, int]]:
    values = sorted((haversine(point, anchor), index) for index, point in enumerate(points))
    return values[: min(count, len(values))]


def best_slice(
    segments: Sequence[Sequence[Point]],
    start: tuple[float, float],
    end: tuple[float, float],
    label: str,
    max_anchor_distance_m: float = 4_000,
) -> list[Point]:
    """Extract the best contiguous recorded path between two anchor locations."""
    straight = haversine(start, end)
    best: tuple[float, list[Point], float, float, float] | None = None
    for segment in segments:
        if len(segment) < 4:
            continue
        cumulative = cumulative_distances(segment)
        starts = n_smallest_indices(segment, start)
        ends = n_smallest_indices(segment, end)
        for ds, i in starts:
            for de, j in ends:
                if i == j:
                    continue
                lo, hi = sorted((i, j))
                path_len = cumulative[hi] - cumulative[lo]
                # Reject accidental slices that are implausibly shorter than the
                # straight-line distance between anchors.
                if path_len < max(100.0, straight * 0.72):
                    continue
                score = ds + de + path_len * 0.0008
                candidate = list(segment[lo : hi + 1])
                if i > j:
                    candidate.reverse()
                if best is None or score < best[0]:
                    best = (score, candidate, ds, de, path_len)
    if best is None:
        raise RuntimeError(f"no viable slice for {label}")
    _, candidate, start_error, end_error, path_len = best
    if start_error > max_anchor_distance_m or end_error > max_anchor_distance_m:
        raise RuntimeError(
            f"anchor too far for {label}: start={start_error:.0f} m, end={end_error:.0f} m"
        )
    print(
        f"SLICE {label}: {path_len/1000:.2f} km, "
        f"anchor errors {start_error:.0f}/{end_error:.0f} m, {len(candidate)} pts"
    )
    return candidate


def stitch(parts: Sequence[Sequence[Point]], label: str, max_gap_m: float = 450.0) -> list[Point]:
    result: list[Point] = []
    for part in parts:
        if not part:
            continue
        current = list(part)
        if not result:
            result.extend(current)
            continue
        # Trim a small overlap around the join to the closest pair. This avoids
        # duplicate loops while preserving only recorded geometry.
        tail_start = max(0, len(result) - 220)
        head_end = min(len(current), 220)
        best_gap = float("inf")
        best_i = len(result) - 1
        best_j = 0
        for i in range(tail_start, len(result)):
            for j in range(head_end):
                gap = haversine(result[i], current[j])
                if gap < best_gap:
                    best_gap = gap
                    best_i, best_j = i, j
        if best_gap > max_gap_m:
            raise RuntimeError(f"join gap too large for {label}: {best_gap:.0f} m")
        result = result[: best_i + 1]
        if best_gap < 8.0:
            current = current[best_j + 1 :]
        else:
            current = current[best_j:]
        result.extend(current)
        print(f"JOIN {label}: {best_gap:.1f} m")
    return dedupe_points(result)


def dedupe_points(points: Sequence[Point], threshold_m: float = 0.8) -> list[Point]:
    if not points:
        return []
    out = [points[0]]
    for point in points[1:]:
        if haversine(out[-1], point) >= threshold_m:
            out.append(point)
    return out


def max_gap(points: Sequence[Point]) -> float:
    return max((haversine(a, b) for a, b in zip(points, points[1:])), default=0.0)


def elevation_stats(points: Sequence[Point]) -> tuple[float, float, float | None, float | None]:
    sampled: list[float] = []
    last_kept: Point | None = None
    for point in points:
        if point.ele is None:
            continue
        if last_kept is None or haversine(last_kept, point) >= 20.0:
            sampled.append(point.ele)
            last_kept = point
    if not sampled:
        return 0.0, 0.0, None, None
    smoothed: list[float] = []
    for i in range(len(sampled)):
        lo = max(0, i - 2)
        hi = min(len(sampled), i + 3)
        smoothed.append(statistics.median(sampled[lo:hi]))
    ascent = 0.0
    descent = 0.0
    for a, b in zip(smoothed, smoothed[1:]):
        delta = b - a
        if delta >= 1.2:
            ascent += delta
        elif delta <= -1.2:
            descent += -delta
    return ascent, descent, min(sampled), max(sampled)


def stage_stats(stage: Stage) -> dict[str, object]:
    distance_m = track_distance(stage.points)
    ascent, descent, min_ele, max_ele = elevation_stats(stage.points)
    return {
        "jour": stage.number,
        "fichier": stage.filename,
        "etape": stage.name,
        "distance_km": round(distance_m / 1000, 2),
        "denivele_plus_m": round(ascent),
        "denivele_moins_m": round(descent),
        "altitude_min_m": None if min_ele is None else round(min_ele),
        "altitude_max_m": None if max_ele is None else round(max_ele),
        "points": len(stage.points),
        "ecart_max_entre_points_m": round(max_gap(stage.points), 1),
        "sources": " + ".join(stage.source_names),
    }


def make_root(name: str, description: str) -> ET.Element:
    root = ET.Element(
        q("gpx"),
        {
            "version": "1.1",
            "creator": "OpenAI - Picos west traverse builder",
            f"{{{XSI_NS}}}schemaLocation": f"{GPX_NS} http://www.topografix.com/GPX/1/1/gpx.xsd",
        },
    )
    metadata = ET.SubElement(root, q("metadata"))
    ET.SubElement(metadata, q("name")).text = name
    ET.SubElement(metadata, q("desc")).text = description
    link = ET.SubElement(metadata, q("link"), {"href": f"https://github.com/{SOURCE_REPO}/tree/{SOURCE_COMMIT}/{SOURCE_DIR}"})
    ET.SubElement(link, q("text")).text = "Recorded source tracks"
    return root


def add_waypoint(root: ET.Element, waypoint: Waypoint) -> None:
    node = ET.SubElement(root, q("wpt"), {"lat": f"{waypoint.lat:.8f}", "lon": f"{waypoint.lon:.8f}"})
    ET.SubElement(node, q("name")).text = waypoint.name
    ET.SubElement(node, q("desc")).text = waypoint.description
    ET.SubElement(node, q("sym")).text = waypoint.symbol
    ET.SubElement(node, q("type")).text = waypoint.kind
    if waypoint.url:
        link = ET.SubElement(node, q("link"), {"href": waypoint.url})
        ET.SubElement(link, q("text")).text = "Information"


def add_track(root: ET.Element, name: str, description: str, points: Sequence[Point], source_names: Sequence[str]) -> None:
    track = ET.SubElement(root, q("trk"))
    ET.SubElement(track, q("name")).text = name
    ET.SubElement(track, q("desc")).text = description
    ET.SubElement(track, q("src")).text = " + ".join(source_names)
    segment = ET.SubElement(track, q("trkseg"))
    for point in points:
        node = ET.SubElement(segment, q("trkpt"), {"lat": f"{point.lat:.8f}", "lon": f"{point.lon:.8f}"})
        if point.ele is not None:
            ET.SubElement(node, q("ele")).text = f"{point.ele:.1f}"
        if point.time:
            ET.SubElement(node, q("time")).text = point.time


def indent_xml(element: ET.Element, level: int = 0) -> None:
    indent = "\n" + level * "  "
    if len(element):
        if not element.text or not element.text.strip():
            element.text = indent + "  "
        for child in element:
            indent_xml(child, level + 1)
        if not child.tail or not child.tail.strip():
            child.tail = indent
    if level and (not element.tail or not element.tail.strip()):
        element.tail = indent


def write_gpx(path: Path, name: str, description: str, tracks: Sequence[Stage], waypoints: Sequence[Waypoint] = ()) -> None:
    root = make_root(name, description)
    for waypoint in waypoints:
        add_waypoint(root, waypoint)
    for stage in tracks:
        add_track(root, stage.name, stage.description, stage.points, stage.source_names)
    indent_xml(root)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    # Validate immediately.
    ET.parse(path)


def fetch_brouter_exit() -> list[Point] | None:
    start = ANCHORS["Amieva"]
    end = ANCHORS["Precendi bus"]
    lonlats = f"{start[1]},{start[0]}|{end[1]},{end[0]}"
    query = urllib.parse.urlencode(
        {
            "lonlats": lonlats,
            "profile": "trekking",
            "alternativeidx": "0",
            "format": "gpx",
        }
    )
    url = f"https://brouter.de/brouter?{query}"
    path = CACHE / "brouter-amieva-precendi.gpx"
    try:
        download(url, path, attempts=3)
        route = best_slice(parse_gpx(path), start, end, "BRouter Amieva-Precendi", max_anchor_distance_m=1_500)
        print(f"BRouter exit connector: {track_distance(route)/1000:.2f} km")
        return route
    except Exception as exc:  # noqa: BLE001 - optional graceful fallback
        print(f"WARNING: could not build BRouter exit connector: {exc}")
        return None


def build_waypoints() -> list[Waypoint]:
    def at(key: str) -> tuple[float, float]:
        return ANCHORS[key]

    data = [
        ("00 - Aéroport OVD", "OVD", "Transport", "Arrivée Volotea. Rejoindre Oviedo puis Cangas de Onís, Arenas de Cabrales et Sotres en bus; vérifier les horaires ALSA.", "Airport", None),
        ("00 - Gare routière Oviedo", "Oviedo bus", "Transport", "Correspondance vers Cangas de Onís.", "Bus", None),
        ("00 - Cangas de Onís", "Cangas de Onis", "Transport / ravitaillement", "Gros ravitaillement avant les Picos.", "City", None),
        ("00 - Arenas de Cabrales", "Arenas de Cabrales", "Transport", "Correspondance estivale vers Sotres.", "Bus", None),
        ("DÉPART - Sotres", "Sotres", "Départ", "Départ de la traversée. Eau, nourriture et hébergement disponibles selon saison.", "Trail Head", None),
        ("JONCTION - Collado de Pandébano", "Pandebano", "Jonction", "Jonction PR-PNPE 21 / GR-PNPE 202. Le seul tronçon répété du voyage est Pandébano-Urriellu.", "Intersection", None),
        ("NUIT 1 - Vega de Urriellu", "Urriellu", "Bivouac / refuge", "Bivouac autorisé au-dessus de 1600 m uniquement entre 1 h avant le coucher et 1 h après le lever. Refuge comme repli météo.", "Lodging", "https://www.miteco.gob.es/es/parques-nacionales-oapn/red-parques-nacionales/parques-nacionales/picos-europa/guia-visitante/normas-recomendaciones.html"),
        ("Bulnes - eau / repas / repli", "Bulnes", "Village", "Village traversé avant Poncebos. Ne pas compter sur toutes les fontaines sans traitement.", "Food", None),
        ("NUIT 2 - Poncebos", "Poncebos", "Hébergement", "Dormir en hébergement légal; bivouac en tente non autorisé à cette altitude. Départ de la Ruta del Cares.", "Lodging", None),
        ("Caín - eau et ravitaillement", "Cain", "Ravitaillement", "Entre Poncebos et Caín, aucune eau potable fiable sur la gorge; partir avec assez d’eau.", "Drinking Water", None),
        ("NUIT 3 - Posada de Valdeón", "Posada de Valdeon", "Hébergement / camping", "Village avec ravitaillement et options légales de nuit.", "Lodging", None),
        ("TRANSIT RAPIDE - Panderruedas", "Panderruedas", "Travaux / restriction", "La traversée PR-PNPE 33 reste possible, mais ne pas stationner dans la campera pendant les travaux; suivre la signalisation.", "Danger Area", "https://parquenacionalpicoseuropa.es/"),
        ("NUIT 4 - Oseja de Sajambre", "Oseja de Sajambre", "Hébergement / sortie bus", "Hébergement en village. Échappatoire: bus vers Cangas de Onís selon jour et saison; vérifier ALSA.", "Lodging", None),
        ("Soto de Sajambre", "Soto de Sajambre", "Village", "Jonction PR-PNPE 10 / GR-PNPE 201.", "City", None),
        ("FIN MONTAGNE - Amieva", "Amieva", "Fin GR-PNPE 201", "Fin de la Senda del Arcediano. Continuer vers Precendi uniquement avec la trace de sortie fournie ou le routage piéton Locus.", "Trail Head", None),
        ("SORTIE - Precendi / arrêt de bus", "Precendi bus", "Bus", "Point de sortie vers Cangas de Onís/Oviedo. Horaires peu fréquents: vérifier ALSA avant de quitter Oseja.", "Bus", None),
    ]
    out: list[Waypoint] = []
    for name, key, kind, description, symbol, url in data:
        lat, lon = at(key)
        out.append(Waypoint(name=name, lat=lat, lon=lon, description=description, kind=kind, symbol=symbol, url=url))
    return out


def main() -> None:
    source_paths: dict[str, Path] = {}
    for key, filename in SOURCE_FILES.items():
        url = source_url(filename)
        destination = CACHE / filename
        source_paths[key] = download(url, destination)
        print(f"SOURCE {key}: {destination.name} ({destination.stat().st_size} bytes)")

    parsed = {key: parse_gpx(path) for key, path in source_paths.items()}
    for key, segments in parsed.items():
        total_points = sum(len(segment) for segment in segments)
        total_km = sum(track_distance(segment) for segment in segments) / 1000
        endpoints = [(segment[0].lat, segment[0].lon, segment[-1].lat, segment[-1].lon) for segment in segments]
        print(f"DIAG {key}: {len(segments)} segments, {total_points} points, {total_km:.2f} km, endpoints={endpoints}")

    # Recorded slices for the marked, conservative traverse.
    gr202_sotres_pande = best_slice(parsed["gr202"], ANCHORS["Sotres"], ANCHORS["Pandebano"], "GR202 Sotres-Pandebano")
    gr202_pande_poncebos = best_slice(parsed["gr202"], ANCHORS["Pandebano"], ANCHORS["Poncebos"], "GR202 Pandebano-Poncebos")
    pr21_pande_urriellu = best_slice(parsed["pr21"], ANCHORS["Pandebano"], ANCHORS["Urriellu"], "PR21 Pandebano-Urriellu")
    pr3_poncebos_posada = best_slice(parsed["pr3"], ANCHORS["Poncebos"], ANCHORS["Posada de Valdeon"], "PR3 Poncebos-Posada")
    pr11_posada_panderruedas = best_slice(parsed["pr11"], ANCHORS["Posada de Valdeon"], ANCHORS["Panderruedas"], "PR11 Posada-Panderruedas")
    pr33_panderruedas_oseja = best_slice(parsed["pr33"], ANCHORS["Panderruedas"], ANCHORS["Oseja de Sajambre"], "PR33 Panderruedas-Oseja")
    pr10_oseja_soto = best_slice(parsed["pr10"], ANCHORS["Oseja de Sajambre"], ANCHORS["Soto de Sajambre"], "PR10 Oseja-Soto")
    gr201_soto_amieva = best_slice(parsed["gr201"], ANCHORS["Soto de Sajambre"], ANCHORS["Amieva"], "GR201 Soto-Amieva")

    stage1_points = stitch([gr202_sotres_pande, pr21_pande_urriellu], "J1 Sotres-Urriellu")
    stage2_points = stitch([list(reversed(pr21_pande_urriellu)), gr202_pande_poncebos], "J2 Urriellu-Poncebos")
    stage4_points = stitch([pr11_posada_panderruedas, pr33_panderruedas_oseja], "J4 Posada-Oseja")
    stage5_points = stitch([pr10_oseja_soto, gr201_soto_amieva], "J5 Oseja-Amieva")

    stages: list[Stage] = [
        Stage(1, "01_Sotres_Vega_de_Urriellu.gpx", "J1 - Sotres → Vega de Urriellu", "Montée par le GR-PNPE 202 jusqu’à Pandébano, puis PR-PNPE 21. Nuit en refuge ou bivouac réglementé au-dessus de 1600 m.", stage1_points, ("GR-PNPE 202", "PR-PNPE 21")),
        Stage(2, "02_Urriellu_Bulnes_Poncebos.gpx", "J2 - Urriellu → Bulnes → Poncebos", "Retour uniquement jusqu’à Pandébano par le PR-PNPE 21, puis descente vers Bulnes et Poncebos par le GR-PNPE 202. Aucun retour à Sotres.", stage2_points, ("PR-PNPE 21", "GR-PNPE 202")),
        Stage(3, "03_Poncebos_Cain_Posada_de_Valdeon.gpx", "J3 - Poncebos → Caín → Posada de Valdeón", "Ruta del Cares en sens montant. Longue gorge exposée, puis montée jusqu’à Posada. Emporter assez d’eau entre Poncebos et Caín.", pr3_poncebos_posada, ("PR-PNPE 3",)),
        Stage(4, "04_Posada_Panderruedas_Oseja.gpx", "J4 - Posada de Valdeón → Panderruedas → Oseja de Sajambre", "Traversée du hayedo vers Panderruedas, puis PR-PNPE 33 jusqu’à Oseja. Traverser rapidement la zone de travaux de Panderruedas et suivre les panneaux.", stage4_points, ("PR-PNPE 11", "PR-PNPE 33")),
        Stage(5, "05_Oseja_Soto_Amieva.gpx", "J5 - Oseja → Soto de Sajambre → Amieva", "PR-PNPE 10 jusqu’à Soto, puis Senda del Arcediano vers Amieva. Journée longue; partir tôt et renoncer en cas de brouillard dense ou d’orage.", stage5_points, ("PR-PNPE 10", "GR-PNPE 201")),
    ]

    exit_points = fetch_brouter_exit()
    if exit_points:
        stages.append(
            Stage(6, "06_Amieva_Precendi_arret_bus.gpx", "Sortie - Amieva → Precendi (arrêt de bus)", "Connecteur piéton généré par BRouter, profil trekking. À utiliser seulement après vérification visuelle dans Locus et sur le terrain.", exit_points, ("BRouter trekking",))
        )

    waypoints = build_waypoints()

    for stage in stages:
        if len(stage.points) < 2:
            raise RuntimeError(f"empty stage {stage.name}")
        if max_gap(stage.points) > 700:
            raise RuntimeError(f"continuity failure {stage.name}: max gap {max_gap(stage.points):.0f} m")
        write_gpx(
            OUT / stage.filename,
            stage.name,
            stage.description,
            [stage],
            waypoints=[
                Waypoint("DÉPART", stage.points[0].lat, stage.points[0].lon, stage.name, "Stage start", "Flag, Green"),
                Waypoint("ARRIVÉE", stage.points[-1].lat, stage.points[-1].lon, stage.name, "Stage finish", "Flag, Red"),
            ],
        )

    write_gpx(
        OUT / "Picos_Traversee_Est_Ouest_COMPLET.gpx",
        "Picos de Europa - traversée est-ouest complète",
        "Sotres → Urriellu → Poncebos → Caín → Posada de Valdeón → Oseja de Sajambre → Amieva/Precendi. Traces enregistrées et découpées sans inventer de traversée technique non balisée.",
        stages,
        waypoints=waypoints,
    )
    write_gpx(
        OUT / "Picos_Traversee_Est_Ouest_POI.gpx",
        "Picos de Europa - nuits, eau, replis et transports",
        "Couche de points à superposer aux traces de la traversée.",
        [],
        waypoints=waypoints,
    )

    stats = [stage_stats(stage) for stage in stages]
    stats_path = OUT / "Picos_Traversee_Est_Ouest_stats.csv"
    with stats_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(stats[0].keys()))
        writer.writeheader()
        writer.writerows(stats)

    total_distance = sum(float(row["distance_km"]) for row in stats if int(row["jour"]) <= 5)
    total_ascent = sum(int(row["denivele_plus_m"]) for row in stats if int(row["jour"]) <= 5)
    total_descent = sum(int(row["denivele_moins_m"]) for row in stats if int(row["jour"]) <= 5)

    source_manifest = {
        "source_repository": SOURCE_REPO,
        "source_commit": SOURCE_COMMIT,
        "source_directory": SOURCE_DIR,
        "sources": {key: source_url(filename) for key, filename in SOURCE_FILES.items()},
        "optional_exit_connector": "BRouter trekking profile" if exit_points else "not generated; use Locus pedestrian routing from Amieva to Precendi",
    }
    (OUT / "SOURCES.json").write_text(json.dumps(source_manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    stage_lines = "\n".join(
        f"J{row['jour']}  {row['etape']} — {row['distance_km']} km, +{row['denivele_plus_m']} / -{row['denivele_moins_m']} m"
        for row in stats
    )
    readme = f"""PICOS DE EUROPA — TRAVERSÉE EST → OUEST POUR LOCUS MAP
================================================================

ITINÉRAIRE
Sotres → Pandébano → Vega de Urriellu → Pandébano → Bulnes → Poncebos
→ Caín → Posada de Valdeón → Panderruedas → Oseja de Sajambre
→ Soto de Sajambre → Amieva → Precendi (si le connecteur 06 a été généré).

Tu ne reviens PAS à Sotres. Le seul tronçon répété est Urriellu → Pandébano,
parce que les sorties directes d’Urriellu vers l’ouest sont des itinéraires de
haute montagne non balisés ou de difficulté très élevée. Le pack choisit la
version balisée et conservatrice.

ÉTAPES CALCULÉES DEPUIS LES GPX
{stage_lines}

Total J1–J5 : {total_distance:.2f} km, environ +{total_ascent} / -{total_descent} m.
Les dénivelés sont recalculés après lissage des altitudes GPS; ils restent
indicatifs et peuvent différer de Locus.

NUITS
- J1 : Vega de Urriellu — refuge ou bivouac réglementé au-dessus de 1600 m.
- J2 : Poncebos — hébergement légal; pas de tente sauvage à cette altitude.
- J3 : Posada de Valdeón — camping/hébergement et ravitaillement.
- J4 : Oseja de Sajambre — hébergement; sortie bus de secours possible.
- J5 : rejoindre Amieva puis Precendi; vérifier le dernier bus AVANT de partir.

IMPORT LOCUS MAP
1. Importer Picos_Traversee_Est_Ouest_COMPLET.gpx.
2. Conserver les 5 traces journalières visibles séparément pour la navigation.
3. Importer Picos_Traversee_Est_Ouest_POI.gpx comme couche de points.
4. Télécharger hors ligne les cartes Asturias + Castilla y León.
5. Désactiver tout recalcul automatique qui remplacerait les traces enregistrées.
6. Le balisage et les déviations temporaires sur place priment sur le GPX.

ALERTES IMPORTANTES AU 24 AOÛT 2026
- Ruta del Cares rouverte, mais risque permanent de chutes de pierres, augmenté
  pendant/après pluie ou vent fort.
- Campera de Panderruedas restreinte pour travaux. Le passage vers le PR-PNPE 33
  reste annoncé possible : traverser sans stationner et respecter la signalisation.
- Le Parc déconseille actuellement de boire aux fontaines basses ou proches du
  bétail sans garantie sanitaire. Porter/traiter l’eau.
- Vérifier les alertes officielles et AEMET la veille de chaque étape.

BIVOUAC
Dans le Parc national, la tente sauvage est interdite. Le bivouac avec tente est
seulement permis au-dessus de 1600 m, montage au plus tôt 1 h avant le coucher
du soleil et démontage au plus tard 1 h après le lever. Dans ce plan, seule la
nuit d’Urriellu est conçue comme bivouac.

SÉCURITÉ
- Ne pas remplacer J2 par la Canal de Camburero : itinéraire officiel classé
  TRÈS HAUTE difficulté, extrême dureté et sentier supérieur à peine marqué.
- Pas de départ dans la haute montagne avec orage, brouillard dense ou vent fort.
- GPX hors ligne + batterie externe + 2,5–3 L de capacité d’eau.
- Prévenir quelqu’un du plan et envoyer un point chaque soir.
- En urgence : 112.

SOURCES
Voir SOURCES.json. Les géométries principales proviennent de traces enregistrées
IGN/Parc reprises dans le dépôt public SenderLink au commit figé
{SOURCE_COMMIT}. Le connecteur optionnel Amieva–Precendi est généré séparément
par BRouter et doit être contrôlé visuellement dans Locus.
"""
    (OUT / "README_Picos_Traversee_Est_Ouest.txt").write_text(readme, encoding="utf-8")

    # Human-readable validation report.
    report_lines = ["VALIDATION GPX", "==============", ""]
    for row in stats:
        report_lines.append(
            f"{row['fichier']}: {row['distance_km']} km, {row['points']} points, "
            f"max gap {row['ecart_max_entre_points_m']} m"
        )
    report_lines.append("")
    report_lines.append("All XML files parsed successfully after writing.")
    (OUT / "VALIDATION.txt").write_text("\n".join(report_lines), encoding="utf-8")

    zip_path = ROOT / "dist" / "Picos_Traversee_Est_Ouest_LocusMap.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(OUT.iterdir()):
            archive.write(path, arcname=path.name)

    print("\nSTATS")
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    print(f"\nZIP {zip_path} ({zip_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
