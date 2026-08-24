#!/usr/bin/env python3
"""Run the v2 builder with automatic BRouter closure of residual joins."""

from __future__ import annotations

from collections.abc import Sequence

import build_picos_west_gpx as b
import build_picos_west_gpx_v2 as v2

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
                connector = v2.brouter_between(
                    previous[-1],
                    part[0],
                    f"{label}-join-{index}",
                )
                expanded.append(connector)
        expanded.append(part)
    return _original_stitch(expanded, label, max_gap_m=max_gap_m)


b.stitch = continuous_stitch

if __name__ == "__main__":
    v2.build()
