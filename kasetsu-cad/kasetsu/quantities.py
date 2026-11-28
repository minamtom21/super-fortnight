"""数量集計。概算用（正式な積算は社内の積算基準で確認すること）。"""
from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

from . import geometry as g
from .model import Layout

HEADER = ["区分", "項目", "仕様", "数量", "単位", "備考"]


def compute(lay: Layout) -> list[dict]:
    rows: list[dict] = []
    sc, spec = lay.scaffold, lay.spec
    if sc:
        s = spec["scaffold"]
        outer_len = sum(f.length_outer for f in sc.faces)
        rows += [
            _row("足場", "足場架面積", s["type"], outer_len * sc.total_height, "掛m2",
                 f"外周{outer_len:.2f}m × 高さ{sc.total_height:.2f}m"),
            _row("足場", "足場外周長", f"建地間隔{s['frame_width']}m", outer_len, "m", ""),
            _row("足場", "段数", f"1段{s['lift_height']}m", sc.lifts, "段", ""),
            _row("足場", "建地（支柱）", f"最大スパン{s['max_span']}m", len(sc.posts), "本",
                 "内外合計・全高1本換算"),
            _row("足場", "作業床面積", "全段合計", (g.area(sc.outer) - g.area(sc.inner)) * sc.lifts, "m2", ""),
        ]
        for face in sc.faces:
            rows.append(_row("足場", f"足場架面積（{face.label}）", f"{face.spans}スパン",
                             face.length_outer * sc.total_height, "掛m2", ""))
    if lay.fence:
        fc = lay.fence
        length = sum(g.dist(s.a, s.b) for s in fc.segments)
        rows += [
            _row("仮囲い", "仮囲い延長", fc.panel_type, length, "m", f"H={fc.height}m、ゲート部除く"),
            _row("仮囲い", "仮囲い面積", fc.panel_type, length * fc.height, "m2", ""),
        ]
        for t, n in Counter(gt.type for gt in fc.gates).items():
            widths = "・".join(f"{gt.width:g}m" for gt in fc.gates if gt.type == t)
            rows.append(_row("仮囲い", "ゲート", t, n, "箇所", f"W={widths}"))
    for c in lay.cranes:
        rows.append(_row("揚重", c["name"], c["type"], 1, "台",
                         f"作業半径{c['max_radius']}m、マスト{c['mast_height']}m"))
    for o in lay.offices:
        rows.append(_row("仮設建物", o["name"], f"{o['floors']}階建 {o['width']}×{o['depth']}m",
                         o["width"] * o["depth"] * o["floors"], "m2", "延床面積"))
    return rows


def _row(cat, item, spec, qty, unit, note) -> dict:
    q = round(qty, 2) if isinstance(qty, float) else qty
    return dict(zip(HEADER, [cat, item, spec, q, unit, note]))


def write_csv(rows: list[dict], path: Path) -> None:
    # Excelで文字化けしないよう BOM付きUTF-8
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=HEADER)
        w.writeheader()
        w.writerows(rows)
