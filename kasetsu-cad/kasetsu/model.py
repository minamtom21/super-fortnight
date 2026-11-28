"""仕様JSONの読込・検証と、仮設要素の配置計算（CAD非依存のレイアウト層）。"""
from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import geometry as g

VEHICLE_GATE_MIN = 3.0   # これ以上の幅を車両ゲートとみなす(m)
GATE_APRON = 8.0         # 車両ゲート前面に確保する搬入スペースの奥行(m)
WALK_APRON = 1.5         # 通用口前面の通路(m)


def apron_depth(width: float) -> float:
    return GATE_APRON if width >= VEHICLE_GATE_MIN else WALK_APRON

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema" / "kasetsu_spec.schema.json"

DEFAULTS = {
    "scaffold": {"type": "枠組足場", "clearance": 0.3, "frame_width": 0.9, "max_span": 1.829,
                 "lift_height": 1.725, "top_extra": 1.5},
    "fence": {"height": 3.0, "panel_type": "万能鋼板", "setback": 0.0, "gates": []},
    "gate": {"type": "引戸ゲート"},
    "crane": {"type": "タワークレーン"},
    "office": {"name": "現場事務所", "floors": 1, "floor_height": 2.8},
}


class SpecError(ValueError):
    """仕様JSONが不正。messages に人が読めるエラー一覧を持つ。"""

    def __init__(self, messages: list[str]):
        super().__init__("\n".join(messages))
        self.messages = messages


def load_spec(path_or_dict: str | Path | dict) -> dict:
    if isinstance(path_or_dict, dict):
        spec = copy.deepcopy(path_or_dict)
    else:
        spec = json.loads(Path(path_or_dict).read_text(encoding="utf-8"))
    validate_spec(spec)
    return apply_defaults(spec)


def validate_spec(spec: dict) -> None:
    import jsonschema

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(spec), key=lambda e: list(e.absolute_path))
    if errors:
        msgs = []
        for e in errors:
            loc = "/".join(str(p) for p in e.absolute_path) or "(ルート)"
            msgs.append(f"{loc}: {e.message}")
        raise SpecError(msgs)


def apply_defaults(spec: dict) -> dict:
    s = copy.deepcopy(spec)
    s["building"].setdefault("name", "計画建物")
    if "scaffold" in s:
        s["scaffold"] = {**DEFAULTS["scaffold"], **s["scaffold"]}
    if "fence" in s:
        s["fence"] = {**DEFAULTS["fence"], **s["fence"]}
        s["fence"]["gates"] = [{**DEFAULTS["gate"], **gt} for gt in s["fence"]["gates"]]
    h = s["building"]["height"]
    cranes = []
    for i, c in enumerate(s.get("cranes", [])):
        c = {**DEFAULTS["crane"], "name": f"クレーン{i + 1}", **c}
        c.setdefault("mast_height", h + 10.0)
        c.setdefault("jib_length", c["max_radius"])
        cranes.append(c)
    s["cranes"] = cranes
    s["site_offices"] = [{**DEFAULTS["office"], **o} for o in s.get("site_offices", [])]
    return s


# ---------------------------------------------------------------- レイアウト

@dataclass
class ScaffoldFace:
    label: str            # 方位（北面など）
    inner: tuple[g.Point, g.Point]
    outer: tuple[g.Point, g.Point]
    length_outer: float   # 外側建地線の長さ（架面積算定用）
    spans: int


@dataclass
class ScaffoldLayout:
    inner: g.Polygon
    outer: g.Polygon
    faces: list[ScaffoldFace]
    posts: list[g.Point]          # 建地位置（内・外）
    lifts: int
    total_height: float
    lift_height: float
    platform_levels: list[float]  # 作業床の高さ


@dataclass
class FenceSegment:
    edge: int
    a: g.Point
    b: g.Point


@dataclass
class GateLayout:
    edge: int
    a: g.Point
    b: g.Point
    width: float
    type: str
    apron: g.Polygon = field(default_factory=list)  # ゲート前面の搬入スペース（敷地内側）


@dataclass
class FenceLayout:
    line: g.Polygon
    segments: list[FenceSegment]
    gates: list[GateLayout]
    height: float
    panel_type: str


@dataclass
class Layout:
    spec: dict
    site: g.Polygon
    building: g.Polygon
    scaffold: ScaffoldLayout | None
    fence: FenceLayout | None
    offices: list[dict] = field(default_factory=list)   # dict に polygon を追加
    cranes: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)   # レイアウト中に分かった致命的問題


def build_layout(spec: dict) -> Layout:
    site = g.to_polygon(spec["site"]["boundary"])
    bldg = g.to_polygon(spec["building"]["footprint"])
    lay = Layout(spec=spec, site=site, building=bldg, scaffold=None, fence=None)

    if "scaffold" in spec:
        lay.scaffold = _layout_scaffold(spec["scaffold"], bldg, spec["building"]["height"])
    if "fence" in spec:
        lay.fence = _layout_fence(spec["fence"], site, lay.problems)
    for o in spec["site_offices"]:
        lay.offices.append({**o, "polygon": g.rect(tuple(o["position"]), o["width"], o["depth"]),
                            "height": o["floors"] * o["floor_height"]})
    for c in spec["cranes"]:
        lay.cranes.append({**c, "position": (float(c["position"][0]), float(c["position"][1]))})
    return lay


def _layout_scaffold(sc: dict, bldg: g.Polygon, bldg_height: float) -> ScaffoldLayout:
    inner = g.offset_polygon(bldg, sc["clearance"])
    outer = g.offset_polygon(bldg, sc["clearance"] + sc["frame_width"])
    ccw = g.signed_area(bldg) > 0
    lifts = math.ceil((bldg_height + sc["top_extra"]) / sc["lift_height"] - 1e-9)
    total_h = lifts * sc["lift_height"]
    faces, posts = [], []
    n = len(bldg)
    for i in range(n):
        ia, ib = inner[i], inner[(i + 1) % n]
        oa, ob = outer[i], outer[(i + 1) % n]
        # スパン数は長い外側線で決め、内外の建地を対にする
        spans = max(1, math.ceil(g.dist(oa, ob) / sc["max_span"] - 1e-9))
        posts += [g.lerp(ia, ib, k / spans) for k in range(spans)]
        posts += [g.lerp(oa, ob, k / spans) for k in range(spans)]
        faces.append(ScaffoldFace(label=f"{g.edge_direction_label(bldg[i], bldg[(i + 1) % n], ccw)}-辺{i + 1}",
                                  inner=(ia, ib), outer=(oa, ob),
                                  length_outer=g.dist(oa, ob), spans=spans))
    levels = [sc["lift_height"] * k for k in range(1, lifts + 1)]
    return ScaffoldLayout(inner=inner, outer=outer, faces=faces, posts=posts, lifts=lifts,
                          total_height=total_h, lift_height=sc["lift_height"], platform_levels=levels)


def _layout_fence(fc: dict, site: g.Polygon, problems: list[str]) -> FenceLayout:
    line = g.offset_polygon(site, -fc["setback"]) if fc["setback"] > 0 else list(site)
    n = len(line)
    gates_by_edge: dict[int, list[tuple[float, float, dict]]] = {}
    for gt in fc["gates"]:
        e = gt["edge"]
        if e >= n:
            problems.append(f"ゲート（{gt['type']}）の辺番号 {e} が存在しません（辺は0〜{n - 1}）")
            continue
        a, b = line[e], line[(e + 1) % n]
        length = g.dist(a, b)
        lo, hi = gt["position"] - gt["width"] / 2, gt["position"] + gt["width"] / 2
        if lo < 0 or hi > length:
            problems.append(f"ゲート（{gt['type']}）が辺{e}（長さ{length:.2f}m）からはみ出しています"
                            f"（範囲 {lo:.2f}〜{hi:.2f}m）")
            continue
        gates_by_edge.setdefault(e, []).append((lo, hi, gt))
    segments, gates = [], []
    ccw = g.signed_area(line) > 0
    for e in range(n):
        a, b = line[e], line[(e + 1) % n]
        length = g.dist(a, b)
        cuts = sorted(gates_by_edge.get(e, []), key=lambda x: x[0])
        for (lo1, hi1, _), (lo2, _, _) in zip(cuts, cuts[1:]):
            if lo2 < hi1:
                problems.append(f"辺{e}のゲート同士が重なっています")
        pos = 0.0
        for lo, hi, gt in cuts:
            if lo > pos + 1e-6:
                segments.append(FenceSegment(e, g.lerp(a, b, pos / length), g.lerp(a, b, lo / length)))
            ga, gb = g.lerp(a, b, lo / length), g.lerp(a, b, hi / length)
            gates.append(GateLayout(e, ga, gb, gt["width"], gt["type"],
                                    _apron(ga, gb, ccw, apron_depth(gt["width"]))))
            pos = max(pos, hi)
        if length - pos > 1e-6:
            segments.append(FenceSegment(e, g.lerp(a, b, pos / length), b))
    return FenceLayout(line=line, segments=segments, gates=gates,
                       height=fc["height"], panel_type=fc["panel_type"])


def _apron(a: g.Point, b: g.Point, ccw: bool, depth: float) -> g.Polygon:
    """ゲート a-b から敷地内側へ奥行 depth の長方形。"""
    L = g.dist(a, b)
    dx, dy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    nx, ny = (-dy, dx) if ccw else (dy, -dx)  # 内向き法線
    return [a, b, (b[0] + nx * depth, b[1] + ny * depth), (a[0] + nx * depth, a[1] + ny * depth)]
