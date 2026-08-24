#!/usr/bin/env python3
"""Final GPX build: continuous stage boundaries plus residual-gap routing."""

from __future__ import annotations

import zipfile
from collections.abc import Sequence

import build_picos_west_gpx as b
import build_picos_west_gpx_v2 as v2

# Exact common endpoint in the recorded PR-PNPE 3 and PR-PNPE 11 files.
# Using it as the Posada anchor makes J3 end exactly where J4 begins.
b.ANCHORS["Posada de Valdeon"] = (43.15077849000005, -4.918524337999941)

_original_stitch = b.stitch


def continuous_stitch(
    parts: Sequence[Sequence[b.Point]],
    label: str,
    max_gap_m: float = 450.0,
) -> list[b.Point]:
    expanded: list[Sequence[b.Point]] = []
    nonempty = [list(part) for part in parts if part]
    for index, part in enumerate(nonempty):
        if expanded:
            previous = expanded[-1]
            gap = b.haversine(previous[-1], part[0])
            if gap > max_gap_m:
                expanded.append(
                    v2.brouter_between(
                        previous[-1],
                        part[0],
                        f"{label}-join-{index}",
                    )
                )
        expanded.append(part)
    return _original_stitch(expanded, label, max_gap_m=max_gap_m)


b.stitch = continuous_stitch


def first_and_last(path):
    segments = b.parse_gpx(path)
    if not segments:
        raise RuntimeError(f"no segment in {path}")
    return segments[0][0], segments[-1][-1]


if __name__ == "__main__":
    v2.build()

    stage_files = [
        b.OUT / "01_Sotres_Vega_de_Urriellu.gpx",
        b.OUT / "02_Urriellu_Bulnes_Poncebos.gpx",
        b.OUT / "03_Poncebos_Cain_Posada_de_Valdeon.gpx",
        b.OUT / "04_Posada_Panderruedas_Oseja.gpx",
        b.OUT / "05_Oseja_Soto_Amieva.gpx",
        b.OUT / "06_Amieva_Precendi_arret_bus.gpx",
    ]
    endpoints = [first_and_last(path) for path in stage_files]
    boundary_lines = []
    for index in range(len(endpoints) - 1):
        gap = b.haversine(endpoints[index][1], endpoints[index + 1][0])
        boundary_lines.append(
            f"Boundary J{index + 1}->J{index + 2}: {gap:.1f} m"
        )
        if gap > 20.0:
            raise RuntimeError(
                f"inter-stage continuity failure J{index + 1}->J{index + 2}: {gap:.1f} m"
            )

    validation_path = b.OUT / "VALIDATION.txt"
    validation_path.write_text(
        validation_path.read_text(encoding="utf-8")
        + "\n\nINTER-STAGE CONTINUITY\n"
        + "----------------------\n"
        + "\n".join(boundary_lines)
        + "\n",
        encoding="utf-8",
    )

    # Rebuild the user ZIP so the enhanced validation report is included.
    zip_path = b.ROOT / "dist" / "Picos_Traversee_Est_Ouest_LocusMap.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(b.OUT.iterdir()):
            archive.write(path, arcname=path.name)

    print("\n" + "\n".join(boundary_lines))
    print(f"FINAL ZIP {zip_path} ({zip_path.stat().st_size} bytes)")
