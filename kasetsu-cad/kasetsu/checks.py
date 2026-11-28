"""仮設計画の自動チェック。結果は人のレビュー前の一次スクリーニング用。"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from . import geometry as g
from .model import Layout

ERROR, WARNING, INFO = "ERROR", "WARNING", "INFO"
MAST_MARGIN = 3.0  # 足場最上部からマスト（フック上限の目安）までの最低離隔(m)


@dataclass
class Finding:
    level: str
    code: str
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


def run_checks(lay: Layout) -> list[Finding]:
    f: list[Finding] = [Finding(ERROR, "LAYOUT", p) for p in lay.problems]
    site = lay.site
    fence_line = lay.fence.line if lay.fence else site

    if not _poly_within(lay.building, site):
        f.append(Finding(ERROR, "BLDG_OUTSIDE_SITE", "建物外周が敷地境界からはみ出しています"))

    sc = lay.scaffold
    if sc:
        if not _poly_within(sc.outer, site):
            f.append(Finding(ERROR, "SCAFFOLD_OUTSIDE_SITE",
                             "足場の外側線が敷地境界を越えています（道路・隣地の占用協議が必要）"))
        elif lay.fence and not _poly_within(sc.outer, fence_line):
            f.append(Finding(WARNING, "SCAFFOLD_OUTSIDE_FENCE", "足場の外側線が仮囲いの外に出ています"))
        gap = _min_gap(sc.outer, fence_line)
        if gap < 0.6:
            f.append(Finding(WARNING, "SCAFFOLD_FENCE_GAP",
                             f"足場と仮囲いの離れが {gap:.2f}m しかありません（通路0.6m以上が目安）"))

    for o in lay.offices:
        name = o["name"]
        if not _poly_within(o["polygon"], fence_line):
            f.append(Finding(ERROR, "OFFICE_OUTSIDE", f"{name}が仮囲いの内側に収まっていません"))
        if g.polygons_overlap(o["polygon"], lay.building):
            f.append(Finding(ERROR, "OFFICE_HITS_BLDG", f"{name}が建物と重なっています"))
        if sc and g.polygons_overlap(o["polygon"], sc.outer):
            f.append(Finding(ERROR, "OFFICE_HITS_SCAFFOLD", f"{name}が足場範囲と重なっています"))
    for i, a in enumerate(lay.offices):
        for b in lay.offices[i + 1:]:
            if g.polygons_overlap(a["polygon"], b["polygon"]):
                f.append(Finding(ERROR, "OFFICE_OVERLAP", f"{a['name']}と{b['name']}が重なっています"))

    targets = list(lay.building) + (list(sc.outer) if sc else [])
    for c in lay.cranes:
        name, p, r = c["name"], c["position"], c["max_radius"]
        if not g.point_in_polygon(p, site):
            f.append(Finding(ERROR, "CRANE_OUTSIDE_SITE", f"{name}の据付位置が敷地外です"))
        if sc and g.point_in_polygon(p, sc.outer) and not g.point_in_polygon(p, sc.inner):
            f.append(Finding(ERROR, "CRANE_ON_SCAFFOLD", f"{name}の据付位置が足場と重なっています"))
        for o in lay.offices:
            if g.point_in_polygon(p, o["polygon"]):
                f.append(Finding(ERROR, "CRANE_ON_OFFICE", f"{name}の据付位置が{o['name']}と重なっています"))
        far = max(g.dist(p, t) for t in targets)
        if far > r:
            f.append(Finding(WARNING, "CRANE_REACH",
                             f"{name}の作業半径{r:.1f}mでは建物・足場の一部に届きません"
                             f"（最遠点まで{far:.1f}m、不足{far - r:.1f}m）"))
        else:
            f.append(Finding(INFO, "CRANE_REACH_OK",
                             f"{name}の作業半径{r:.1f}mで建物・足場全体をカバー（最遠点{far:.1f}m）"))
        to_edge = min(_point_segment_dist(p, a, b) for a, b in g.edges(site))
        if c["jib_length"] > to_edge:
            f.append(Finding(WARNING, "CRANE_OVERSAIL",
                             f"{name}のジブ{c['jib_length']:.1f}mが敷地境界（最短{to_edge:.1f}m）を越えて旋回します"
                             "（旋回範囲制限・近隣協議・航空/電線の確認が必要）"))
        need = (sc.total_height if sc else lay.spec["building"]["height"]) + MAST_MARGIN
        if c["type"] == "タワークレーン" and c["mast_height"] < need:
            f.append(Finding(WARNING, "CRANE_MAST_LOW",
                             f"{name}のマスト高さ{c['mast_height']:.1f}mが足場最上部+{MAST_MARGIN:.0f}m"
                             f"（{need:.1f}m）未満です"))

    if lay.fence:
        for gt in lay.fence.gates:
            for o in lay.offices:
                if g.polygons_overlap(gt.apron, o["polygon"]):
                    f.append(Finding(ERROR, "GATE_BLOCKED",
                                     f"{gt.type}の前面（奥行{_apron_depth(gt.width)}m）を{o['name']}がふさいでいます"))
            for c in lay.cranes:
                if g.point_in_polygon(c["position"], gt.apron):
                    f.append(Finding(ERROR, "GATE_BLOCKED",
                                     f"{gt.type}の前面（奥行{_apron_depth(gt.width)}m）に{c['name']}が据え付けられています"))
    if lay.fence and not lay.fence.gates:
        f.append(Finding(WARNING, "NO_GATE", "仮囲いにゲートがありません（搬出入経路を確認）"))
    elif lay.fence and not any(gt.width >= 6.0 for gt in lay.fence.gates):
        f.append(Finding(WARNING, "NO_TRUCK_GATE", "幅6m以上の車両ゲートがありません"))
    return f


def _poly_within(inner: g.Polygon, outer: g.Polygon) -> bool:
    if not all(g.point_in_polygon(p, outer) for p in inner):
        return False
    return not any(g._segments_cross(a, b, c, d) for a, b in g.edges(inner) for c, d in g.edges(outer))


def _point_segment_dist(p: g.Point, a: g.Point, b: g.Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def _min_gap(p: g.Polygon, q: g.Polygon) -> float:
    """2つの多角形の境界間の最小距離（交差していなければ）。"""
    d = min(_point_segment_dist(v, a, b) for v in p for a, b in g.edges(q))
    return min(d, min(_point_segment_dist(v, a, b) for v in q for a, b in g.edges(p)))


def _apron_depth(width: float) -> str:
    from .model import apron_depth
    return f"{apron_depth(width):g}"


def summarize(findings: list[Finding]) -> dict:
    return {lv: sum(1 for x in findings if x.level == lv) for lv in (ERROR, WARNING, INFO)}
