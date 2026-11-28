"""簡易入力（Copilot Studio の会話で聞き取れる項目だけ）→ 詳細仕様JSON への変換と自動配置。

チャットで座標を打たせるのは現実的でないため、矩形の敷地・建物＋数個の選択肢だけを受け取り、
ゲート・現場事務所・タワークレーンの位置と作業半径はルールで自動決定する。
"""
from __future__ import annotations

import math

from . import geometry as g
from .checks import ERROR, run_checks
from .model import build_layout, load_spec

SIDES = ("南", "北", "東", "西")
CRANE_STEP = 5.0           # 作業半径は5m刻みで切り上げ
CRANE_CLEAR = 3.0          # 足場外側からクレーン中心までの離れ
OFFICE_W, OFFICE_D = 10.8, 5.4
FENCE_SETBACK = 0.2
OFFICE_MARGIN = 1.0

REQUIRED = ("project_name", "site_width", "site_depth", "building_width", "building_depth",
            "building_offset_x", "building_offset_y", "building_height")


class SimpleInputError(ValueError):
    def __init__(self, messages: list[str]):
        super().__init__("\n".join(messages))
        self.messages = messages


def validate_simple(s: dict) -> None:
    msgs = [f"{k} が未入力です" for k in REQUIRED if s.get(k) in (None, "")]
    if msgs:
        raise SimpleInputError(msgs)
    for k in REQUIRED[1:]:
        if not isinstance(s[k], (int, float)) or s[k] < 0:
            msgs.append(f"{k} は0以上の数値で入力してください（入力値: {s[k]!r}）")
    if msgs:
        raise SimpleInputError(msgs)
    if s["building_offset_x"] + s["building_width"] > s["site_width"]:
        msgs.append("建物が敷地の東側からはみ出しています（building_offset_x + building_width > site_width）")
    if s["building_offset_y"] + s["building_depth"] > s["site_depth"]:
        msgs.append("建物が敷地の北側からはみ出しています（building_offset_y + building_depth > site_depth）")
    if s.get("gate_side", "南") not in SIDES:
        msgs.append(f"gate_side は {'/'.join(SIDES)} のいずれかです")
    if msgs:
        raise SimpleInputError(msgs)


def expand(simple: dict) -> tuple[dict, list[str]]:
    """簡易入力 → (詳細仕様, 自動配置で解消できなかったエラー一覧)。"""
    validate_simple(simple)
    W, D = float(simple["site_width"]), float(simple["site_depth"])
    bx, by = float(simple["building_offset_x"]), float(simple["building_offset_y"])
    bw, bd = float(simple["building_width"]), float(simple["building_depth"])
    side = simple.get("gate_side", "南")
    spec = {
        "schema_version": "1.0",
        "project": {k: v for k, v in (("name", simple["project_name"]), ("code", simple.get("project_code")),
                                      ("requested_by", simple.get("requested_by"))) if v},
        "site": {"boundary": [[0, 0], [W, 0], [W, D], [0, D]]},
        "building": {"name": simple.get("building_name", "計画建物"),
                     "footprint": [[bx, by], [bx + bw, by], [bx + bw, by + bd], [bx, by + bd]],
                     "height": float(simple["building_height"])},
        "scaffold": {"type": simple.get("scaffold_type", "枠組足場")},
        "fence": {"height": float(simple.get("fence_height", 3.0)), "setback": FENCE_SETBACK, "gates": []},
    }
    if simple.get("floors"):
        spec["building"]["floors"] = int(simple["floors"])

    # 一度レイアウトして足場外形を得る
    base = load_spec(spec)
    sc = build_layout(base).scaffold
    ox0, oy0 = min(p[0] for p in sc.outer), min(p[1] for p in sc.outer)
    ox1, oy1 = max(p[0] for p in sc.outer), max(p[1] for p in sc.outer)

    # ゲート：指定した辺のうち、足場の正面を避けた一番広い区間の中央に幅8m
    edge = {"南": 0, "東": 1, "北": 2, "西": 3}[side]
    edge_len = W if side in ("南", "北") else D
    lo, hi = (ox0, ox1) if side in ("南", "北") else (oy0, oy1)
    # 辺の始点からの距離に変換（東・北・西の辺は向きが逆になる点に注意）
    if side in ("北", "西"):
        lo, hi = edge_len - hi, edge_len - lo
    gaps = [(0.0, lo), (hi, edge_len)]
    gap = max(gaps, key=lambda x: x[1] - x[0])
    gate_w = 8.0 if gap[1] - gap[0] >= 10.0 else 6.0
    gate_pos = (gap[0] + gap[1]) / 2 if gap[1] - gap[0] >= gate_w + 2 else edge_len / 2
    spec["fence"]["gates"].append({"edge": edge, "position": round(gate_pos, 2), "width": gate_w,
                                   "type": "大型引戸ゲート"})

    # 現場事務所：4隅の候補から、足場・建物に当たらずゲートに近い位置
    if simple.get("office_floors", 2):
        spec["site_offices"] = []
        gate_pt = _edge_point(W, D, edge, gate_pos)
        m = FENCE_SETBACK + OFFICE_MARGIN
        cands = [(m, m), (W - m - OFFICE_W, m), (W - m - OFFICE_W, D - m - OFFICE_D), (m, D - m - OFFICE_D)]
        cands.sort(key=lambda p: g.dist(gate_pt, (p[0] + OFFICE_W / 2, p[1] + OFFICE_D / 2)))
        aprons = [gt.apron for gt in build_layout(load_spec(spec)).fence.gates]
        for x, y in cands:
            poly = g.rect((x, y), OFFICE_W, OFFICE_D)
            if (x >= 0 and y >= 0 and not g.polygons_overlap(poly, sc.outer)
                    and not any(g.polygons_overlap(poly, ap) for ap in aprons)):
                spec["site_offices"].append({"name": "現場事務所", "position": [round(x, 2), round(y, 2)],
                                             "width": OFFICE_W, "depth": OFFICE_D,
                                             "floors": int(simple.get("office_floors", 2))})
                break

    # タワークレーン：足場外側の4辺中央の候補から、必要作業半径が最小になる位置
    aprons = [gt.apron for gt in build_layout(load_spec(spec)).fence.gates]
    if simple.get("crane", "タワークレーン") == "タワークレーン":
        targets = g.to_polygon(spec["building"]["footprint"]) + list(sc.outer)
        cx, cy = (ox0 + ox1) / 2, (oy0 + oy1) / 2
        cands = [(cx, oy0 - CRANE_CLEAR), (cx, oy1 + CRANE_CLEAR), (ox0 - CRANE_CLEAR, cy), (ox1 + CRANE_CLEAR, cy)]
        offices = [g.rect(tuple(o["position"]), o["width"], o["depth"]) for o in spec.get("site_offices", [])]
        best = None
        for p in cands:
            if not (1.0 <= p[0] <= W - 1.0 and 1.0 <= p[1] <= D - 1.0):
                continue
            if any(g.point_in_polygon(p, o) for o in offices) or any(g.point_in_polygon(p, ap) for ap in aprons):
                continue
            need = max(g.dist(p, t) for t in targets)
            if best is None or need < best[1]:
                best = (p, need)
        if best:
            (px, py), need = best
            r = math.ceil(need / CRANE_STEP) * CRANE_STEP
            spec["cranes"] = [{"name": "TC-1", "type": "タワークレーン", "position": [round(px, 2), round(py, 2)],
                               "max_radius": r, "jib_length": r,
                               "mast_height": math.ceil((sc.total_height + 8.0) / 5) * 5}]

    # 自動配置の結果が致命的エラーにならないことを確認（なれば呼び出し側で人に返す）
    final = load_spec(spec)
    errs = [x.message for x in run_checks(build_layout(final)) if x.level == ERROR]
    return spec, errs


def _edge_point(W, D, edge, pos):
    return [(pos, 0.0), (W, pos), (W - pos, D), (0.0, D - pos)][edge]
