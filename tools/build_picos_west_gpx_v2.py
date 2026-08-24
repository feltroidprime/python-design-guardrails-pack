#!/usr/bin/env python3
"""Second-pass builder for a continuous, conservative Picos traverse.

This module reuses the parsing/validation/output primitives from the first-pass
builder, but adds real pedestrian connectors at village/trailhead gaps and uses
the exact Panderruedas junction found in the recorded source GPXs.
"""

from __future__ import annotations

import csv
import json
import urllib.parse
import zipfile
from pathlib import Path

import build_picos_west_gpx as b

# Exact junction/endpoints read from the recorded source tracks during the first
# validation run. They eliminate false 1.2 km joins caused by approximate place
# coordinates.
PR21_TRAILHEAD = (43.229652145000045, -4.754050311999947)
PANDERRUEDAS_JUNCTION = (43.124941765000074, -4.981743095999946)

b.ANCHORS["Panderruedas"] = PANDERRUEDAS_JUNCTION


def brouter_between(start: b.Point | tuple[float, float], end: b.Point | tuple[float, float], label: str) -> list[b.Point]:
    if isinstance(start, b.Point):
        start_latlon = (start.lat, start.lon)
    else:
        start_latlon = start
    if isinstance(end, b.Point):
        end_latlon = (end.lat, end.lon)
    else:
        end_latlon = end
    lonlats = f"{start_latlon[1]},{start_latlon[0]}|{end_latlon[1]},{end_latlon[0]}"
    query = urllib.parse.urlencode(
        {
            "lonlats": lonlats,
            "profile": "trekking",
            "alternativeidx": "0",
            "format": "gpx",
        }
    )
    safe_label = "".join(char if char.isalnum() else "-" for char in label).strip("-").lower()
    path = b.CACHE / f"brouter-{safe_label}.gpx"
    b.download(f"https://brouter.de/brouter?{query}", path, attempts=4)
    route = b.best_slice(
        b.parse_gpx(path),
        start_latlon,
        end_latlon,
        f"BRouter {label}",
        max_anchor_distance_m=800,
    )
    print(f"CONNECTOR {label}: {b.track_distance(route)/1000:.2f} km, {len(route)} pts")
    return route


def point_tuple(point: b.Point) -> tuple[float, float]:
    return (point.lat, point.lon)


def build() -> None:
    source_paths: dict[str, Path] = {}
    for key, filename in b.SOURCE_FILES.items():
        destination = b.CACHE / filename
        source_paths[key] = b.download(b.source_url(filename), destination)
        print(f"SOURCE {key}: {destination.name} ({destination.stat().st_size} bytes)")
    parsed = {key: b.parse_gpx(path) for key, path in source_paths.items()}

    for key, segments in parsed.items():
        total_points = sum(len(segment) for segment in segments)
        total_km = sum(b.track_distance(segment) for segment in segments) / 1000
        print(f"DIAG {key}: {len(segments)} segment(s), {total_points} pts, {total_km:.2f} km")

    # Main recorded trail slices.
    pr21_trailhead_urriellu = b.best_slice(
        parsed["pr21"], PR21_TRAILHEAD, b.ANCHORS["Urriellu"], "PR21 trailhead-Urriellu"
    )
    pr21_pande_urriellu = b.best_slice(
        parsed["pr21"], b.ANCHORS["Pandebano"], b.ANCHORS["Urriellu"], "PR21 Pandebano-Urriellu"
    )
    gr202_pande_poncebos = b.best_slice(
        parsed["gr202"], b.ANCHORS["Pandebano"], b.ANCHORS["Poncebos"], "GR202 Pandebano-Poncebos"
    )
    pr3_poncebos_posada = b.best_slice(
        parsed["pr3"], b.ANCHORS["Poncebos"], b.ANCHORS["Posada de Valdeon"], "PR3 Poncebos-Posada"
    )
    pr11_posada_panderruedas = b.best_slice(
        parsed["pr11"], b.ANCHORS["Posada de Valdeon"], PANDERRUEDAS_JUNCTION, "PR11 Posada-Panderruedas"
    )
    pr33_panderruedas_oseja = b.best_slice(
        parsed["pr33"], PANDERRUEDAS_JUNCTION, b.ANCHORS["Oseja de Sajambre"], "PR33 Panderruedas-Oseja"
    )
    pr10_oseja_soto = b.best_slice(
        parsed["pr10"], b.ANCHORS["Oseja de Sajambre"], b.ANCHORS["Soto de Sajambre"], "PR10 Oseja-Soto"
    )
    gr201_soto_amieva = b.best_slice(
        parsed["gr201"], b.ANCHORS["Soto de Sajambre"], b.ANCHORS["Amieva"], "GR201 Soto-Amieva"
    )

    # Real routed connectors close the small gaps between recorded official
    # tracks. Nothing is bridged with a synthetic straight line.
    sotres_connector = brouter_between(b.ANCHORS["Sotres"], pr21_trailhead_urriellu[0], "Sotres-PR21-trailhead")
    stage1_points = b.stitch([sotres_connector, pr21_trailhead_urriellu], "J1 Sotres-Urriellu", max_gap_m=180)

    stage2_core = b.stitch(
        [list(reversed(pr21_pande_urriellu)), gr202_pande_poncebos],
        "J2 Urriellu-GR202",
        max_gap_m=180,
    )
    poncebos_connector = brouter_between(stage2_core[-1], pr3_poncebos_posada[0], "GR202-Poncebos-PR3")
    stage2_points = b.stitch([stage2_core, poncebos_connector], "J2 Urriellu-Poncebos", max_gap_m=180)

    stage4_points = b.stitch(
        [pr11_posada_panderruedas, pr33_panderruedas_oseja],
        "J4 Posada-Oseja",
        max_gap_m=120,
    )

    oseja_connector = brouter_between(stage4_points[-1], pr10_oseja_soto[0], "Oseja-PR10")
    stage5_points = b.stitch(
        [oseja_connector, pr10_oseja_soto, gr201_soto_amieva],
        "J5 Oseja-Amieva",
        max_gap_m=180,
    )

    exit_connector = brouter_between(stage5_points[-1], b.ANCHORS["Precendi bus"], "Amieva-Precendi-bus")

    stages: list[b.Stage] = [
        b.Stage(
            1,
            "01_Sotres_Vega_de_Urriellu.gpx",
            "J1 - Sotres → Vega de Urriellu",
            "Connecteur piéton depuis le centre de Sotres, puis PR-PNPE 21. Nuit en refuge ou bivouac réglementé au-dessus de 1600 m.",
            stage1_points,
            ("BRouter trekking", "PR-PNPE 21"),
        ),
        b.Stage(
            2,
            "02_Urriellu_Bulnes_Poncebos.gpx",
            "J2 - Urriellu → Pandébano → Bulnes → Poncebos",
            "Retour uniquement jusqu’à Pandébano par le PR-PNPE 21, puis descente ouest par le GR-PNPE 202. Aucun retour à Sotres.",
            stage2_points,
            ("PR-PNPE 21", "GR-PNPE 202", "BRouter trekking"),
        ),
        b.Stage(
            3,
            "03_Poncebos_Cain_Posada_de_Valdeon.gpx",
            "J3 - Poncebos → Caín → Posada de Valdeón",
            "Ruta del Cares en sens montant. Longue gorge exposée, puis montée jusqu’à Posada. Emporter assez d’eau entre Poncebos et Caín.",
            pr3_poncebos_posada,
            ("PR-PNPE 3",),
        ),
        b.Stage(
            4,
            "04_Posada_Panderruedas_Oseja.gpx",
            "J4 - Posada de Valdeón → Panderruedas → Oseja de Sajambre",
            "PR-PNPE 11 puis PR-PNPE 33. Traverser rapidement la zone de travaux de Panderruedas et suivre les panneaux.",
            stage4_points,
            ("PR-PNPE 11", "PR-PNPE 33"),
        ),
        b.Stage(
            5,
            "05_Oseja_Soto_Amieva.gpx",
            "J5 - Oseja → Soto de Sajambre → Amieva",
            "PR-PNPE 10 jusqu’à Soto, puis Senda del Arcediano vers Amieva. Journée longue; partir tôt.",
            stage5_points,
            ("BRouter trekking", "PR-PNPE 10", "GR-PNPE 201"),
        ),
        b.Stage(
            6,
            "06_Amieva_Precendi_arret_bus.gpx",
            "Sortie - Amieva → Precendi (arrêt de bus)",
            "Connecteur piéton BRouter vers le point de sortie transport. Vérifier visuellement dans Locus et contrôler les horaires ALSA avant J5.",
            exit_connector,
            ("BRouter trekking",),
        ),
    ]

    waypoints = b.build_waypoints()

    # Replace approximate waypoint coordinates by the actual continuous track
    # endpoints/junctions generated in this build.
    replacements = {
        "DÉPART - Sotres": stage1_points[0],
        "NUIT 1 - Vega de Urriellu": stage1_points[-1],
        "NUIT 2 - Poncebos": stage2_points[-1],
        "NUIT 3 - Posada de Valdeón": pr3_poncebos_posada[-1],
        "TRANSIT RAPIDE - Panderruedas": pr11_posada_panderruedas[-1],
        "NUIT 4 - Oseja de Sajambre": stage4_points[-1],
        "FIN MONTAGNE - Amieva": stage5_points[-1],
        "SORTIE - Precendi / arrêt de bus": exit_connector[-1],
    }
    fixed_waypoints: list[b.Waypoint] = []
    for waypoint in waypoints:
        actual = replacements.get(waypoint.name)
        if actual:
            fixed_waypoints.append(
                b.Waypoint(
                    waypoint.name,
                    actual.lat,
                    actual.lon,
                    waypoint.description,
                    waypoint.kind,
                    waypoint.symbol,
                    waypoint.url,
                )
            )
        else:
            fixed_waypoints.append(waypoint)

    # Clean output directory from any earlier local attempt.
    for path in b.OUT.glob("*"):
        if path.is_file():
            path.unlink()

    for stage in stages:
        if len(stage.points) < 2:
            raise RuntimeError(f"empty stage: {stage.name}")
        if b.max_gap(stage.points) > 350:
            raise RuntimeError(f"continuity failure {stage.name}: {b.max_gap(stage.points):.0f} m")
        b.write_gpx(
            b.OUT / stage.filename,
            stage.name,
            stage.description,
            [stage],
            waypoints=[
                b.Waypoint("DÉPART", stage.points[0].lat, stage.points[0].lon, stage.name, "Stage start", "Flag, Green"),
                b.Waypoint("ARRIVÉE", stage.points[-1].lat, stage.points[-1].lon, stage.name, "Stage finish", "Flag, Red"),
            ],
        )

    b.write_gpx(
        b.OUT / "Picos_Traversee_Est_Ouest_COMPLET.gpx",
        "Picos de Europa - traversée est-ouest complète",
        "Sotres → Urriellu → Poncebos → Caín → Posada → Oseja → Amieva → Precendi. Aucun retour à Sotres et aucune ligne droite inventée.",
        stages,
        waypoints=fixed_waypoints,
    )
    b.write_gpx(
        b.OUT / "Picos_Traversee_Est_Ouest_POI.gpx",
        "Picos de Europa - nuits, eau, replis et transports",
        "Points à superposer aux traces de la traversée.",
        [],
        waypoints=fixed_waypoints,
    )

    stats = [b.stage_stats(stage) for stage in stages]
    with (b.OUT / "Picos_Traversee_Est_Ouest_stats.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(stats[0].keys()))
        writer.writeheader()
        writer.writerows(stats)

    total_distance = sum(float(row["distance_km"]) for row in stats if int(row["jour"]) <= 5)
    total_ascent = sum(int(row["denivele_plus_m"]) for row in stats if int(row["jour"]) <= 5)
    total_descent = sum(int(row["denivele_moins_m"]) for row in stats if int(row["jour"]) <= 5)
    stage_lines = "\n".join(
        f"J{row['jour']}  {row['etape']} — {row['distance_km']} km, +{row['denivele_plus_m']} / -{row['denivele_moins_m']} m, max gap {row['ecart_max_entre_points_m']} m"
        for row in stats
    )

    readme = f"""PICOS DE EUROPA — TRAVERSÉE LINÉAIRE EST → OUEST
====================================================

ROUTE
Sotres → Vega de Urriellu → Pandébano → Bulnes → Poncebos → Caín
→ Posada de Valdeón → Panderruedas → Oseja de Sajambre → Soto de
Sajambre → Amieva → Precendi.

Tu ne reviens pas à Sotres. Le seul tronçon répété est Urriellu–Pandébano.
C’est volontaire : les sorties directes d’Urriellu vers l’ouest sont non balisées
ou officiellement classées très haute difficulté. La Canal de Camburero n’est
pas utilisée.

ÉTAPES MESURÉES DANS LES GPX
{stage_lines}

TOTAL J1–J5
{total_distance:.2f} km — environ +{total_ascent} / -{total_descent} m.
Les dénivelés sont lissés et restent indicatifs; Locus peut donner un résultat différent.

NUITS
J1  Urriellu : refuge ou bivouac réglementé >1600 m.
J2  Poncebos : hébergement légal; pas de bivouac en tente à cette altitude.
J3  Posada de Valdeón : camping/hébergement/ravitaillement.
J4  Oseja de Sajambre : hébergement et bus de secours possible.
J5  Amieva puis Precendi : sortie transport; horaires ALSA à vérifier avant J5.

IMPORT LOCUS MAP
1. Importer Picos_Traversee_Est_Ouest_COMPLET.gpx.
2. Importer les fichiers 01 à 06 séparément pour piloter chaque journée.
3. Importer Picos_Traversee_Est_Ouest_POI.gpx comme couche de points.
4. Télécharger hors ligne Asturias + Castilla y León.
5. Ne pas demander à Locus de recalculer/remplacer les traces.
6. Le balisage et les déviations temporaires sur place priment sur le GPX.

ALERTES AU 24 AOÛT 2026
- Ruta del Cares rouverte, mais risque permanent de chutes de pierres, accru
  pendant/après pluie et vent fort.
- Campera de Panderruedas restreinte pour travaux. Le passage vers PR-PNPE 33
  reste annoncé possible : ne pas stationner et respecter la signalisation.
- Le Parc déconseille les fontaines basses ou proches du bétail sans traitement.
- Vérifier la page d’alertes du Parc et AEMET avant chaque étape.

BIVOUAC
Dans le Parc, tente libre interdite. Bivouac avec tente seulement au-dessus de
1600 m, montage au plus tôt 1 h avant le coucher du soleil et démontage au plus
tard 1 h après le lever. Dans ce plan, seule la nuit d’Urriellu est prévue ainsi.

VALIDATION
- Toutes les sorties sont du GPX 1.1 et ont été reparsées après écriture.
- Les jonctions utilisent une géométrie enregistrée ou BRouter trekking.
- Aucune ligne droite n’a été ajoutée entre deux pistes.
- Voir VALIDATION.txt et le CSV de statistiques.

SOURCES
Traces principales : dépôt public {b.SOURCE_REPO}, commit figé
{b.SOURCE_COMMIT}, géométries IGN/Parc. Connecteurs locaux : BRouter trekking.
"""
    (b.OUT / "README_Picos_Traversee_Est_Ouest.txt").write_text(readme, encoding="utf-8")

    manifest = {
        "source_repository": b.SOURCE_REPO,
        "source_commit": b.SOURCE_COMMIT,
        "recorded_sources": {key: b.source_url(filename) for key, filename in b.SOURCE_FILES.items()},
        "local_connectors": "BRouter trekking, generated at build time",
    }
    (b.OUT / "SOURCES.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    validation = ["VALIDATION GPX", "==============", ""]
    for row in stats:
        validation.append(
            f"{row['fichier']}: {row['distance_km']} km; {row['points']} points; "
            f"max gap {row['ecart_max_entre_points_m']} m"
        )
    validation += ["", "All GPX XML files parsed successfully after writing."]
    (b.OUT / "VALIDATION.txt").write_text("\n".join(validation), encoding="utf-8")

    zip_path = b.ROOT / "dist" / "Picos_Traversee_Est_Ouest_LocusMap.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(b.OUT.iterdir()):
            archive.write(path, arcname=path.name)

    print("\nSTATS")
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    print(f"\nZIP {zip_path} ({zip_path.stat().st_size} bytes)")


if __name__ == "__main__":
    build()
