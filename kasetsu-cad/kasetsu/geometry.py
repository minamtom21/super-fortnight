"""2D幾何ユーティリティ（外部依存なし）。座標はメートル、(x, y) タプル。"""
from __future__ import annotations

import math
from typing import Sequence

Point = tuple[float, float]
Polygon = list[Point]


def to_polygon(raw: Sequence[Sequence[float]]) -> Polygon:
    pts = [(float(p[0]), float(p[1])) for p in raw]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return pts


def signed_area(poly: Polygon) -> float:
    s = 0.0
    for i, (x1, y1) in enumerate(poly):
        x2, y2 = poly[(i + 1) % len(poly)]
        s += x1 * y2 - x2 * y1
    return s / 2.0


def area(poly: Polygon) -> float:
    return abs(signed_area(poly))


def perimeter(poly: Polygon) -> float:
    return sum(dist(poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly)))


def dist(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def edges(poly: Polygon) -> list[tuple[Point, Point]]:
    return [(poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly))]


def offset_polygon(poly: Polygon, d: float) -> Polygon:
    """多角形を外側へ d だけオフセット（d<0 で内側）。頂点順は保持する。

    各辺を平行移動し、隣接する辺の直線の交点を新しい頂点とする（留め継ぎ）。
    単純な多角形（自己交差なし）で、オフセット後に辺が消えない範囲を前提とする。
    """
    n = len(poly)
    ccw = signed_area(poly) > 0
    lines = []
    for a, b in edges(poly):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length == 0:
            raise ValueError("長さ0の辺があります（重複頂点）")
        # 反時計回りなら右手側が外側
        nx, ny = (dy / length, -dx / length) if ccw else (-dy / length, dx / length)
        lines.append(((a[0] + nx * d, a[1] + ny * d), (dx, dy)))
    out: Polygon = []
    for i in range(n):
        p1, d1 = lines[i - 1]
        p2, d2 = lines[i]
        cross = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(cross) < 1e-12:  # 平行（同一直線上の頂点）
            out.append(p2)
            continue
        t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / cross
        out.append((p1[0] + d1[0] * t, p1[1] + d1[1] * t))
    return out


def point_in_polygon(p: Point, poly: Polygon, eps: float = 1e-9) -> bool:
    """境界上は内側とみなす。"""
    x, y = p
    for a, b in edges(poly):
        if _point_on_segment(p, a, b, eps):
            return True
    inside = False
    for (x1, y1), (x2, y2) in edges(poly):
        if (y1 > y) != (y2 > y):
            xin = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if xin > x:
                inside = not inside
    return inside


def _point_on_segment(p: Point, a: Point, b: Point, eps: float) -> bool:
    cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    if abs(cross) > eps * max(1.0, dist(a, b)):
        return False
    return (min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
            and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps)


def _segments_cross(a: Point, b: Point, c: Point, d: Point) -> bool:
    """端点の接触を除く真の交差のみ True。"""
    def orient(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return 0 if abs(v) < 1e-12 else (1 if v > 0 else -1)
    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    return o1 * o2 < 0 and o3 * o4 < 0


def polygons_overlap(p: Polygon, q: Polygon) -> bool:
    """面積を持つ重なりがあれば True（辺が接するだけなら False）。"""
    for a, b in edges(p):
        for c, d in edges(q):
            if _segments_cross(a, b, c, d):
                return True
    if any(_strictly_inside(v, q) for v in p) or any(_strictly_inside(v, p) for v in q):
        return True
    # 同形・重なった多角形（頂点が全て境界上）の対策：重心で判定
    cp, cq = centroid(p), centroid(q)
    return _strictly_inside(cp, q) or _strictly_inside(cq, p)


def _strictly_inside(p: Point, poly: Polygon) -> bool:
    for a, b in edges(poly):
        if _point_on_segment(p, a, b, 1e-9):
            return False
    return point_in_polygon(p, poly)


def centroid(poly: Polygon) -> Point:
    a = signed_area(poly)
    if abs(a) < 1e-12:
        return (sum(x for x, _ in poly) / len(poly), sum(y for _, y in poly) / len(poly))
    cx = cy = 0.0
    for (x1, y1), (x2, y2) in edges(poly):
        f = x1 * y2 - x2 * y1
        cx += (x1 + x2) * f
        cy += (y1 + y2) * f
    return (cx / (6 * a), cy / (6 * a))


def rect(origin: Point, width: float, depth: float) -> Polygon:
    x, y = origin
    return [(x, y), (x + width, y), (x + width, y + depth), (x, y + depth)]


def lerp(a: Point, b: Point, t: float) -> Point:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def divide_edge(a: Point, b: Point, max_span: float) -> list[Point]:
    """辺を max_span 以下の等スパンに分割した点（始点を含み終点を含まない）。"""
    n = max(1, math.ceil(dist(a, b) / max_span - 1e-9))
    return [lerp(a, b, k / n) for k in range(n)]


def edge_direction_label(a: Point, b: Point, ccw: bool) -> str:
    """辺の外向き法線から方位（東西南北）を返す。"""
    dx, dy = b[0] - a[0], b[1] - a[1]
    nx, ny = (dy, -dx) if ccw else (-dy, dx)
    ang = math.degrees(math.atan2(ny, nx)) % 360
    labels = ["東面", "北東面", "北面", "北西面", "西面", "南西面", "南面", "南東面"]
    return labels[int(((ang + 22.5) % 360) // 45)]
