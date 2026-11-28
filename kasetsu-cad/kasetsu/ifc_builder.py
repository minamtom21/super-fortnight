"""レイアウトからIFC4を生成する。Archicad 28 の「結合」/「開く」で読み込む前提。

方針:
- 全要素を IfcBuildingElementProxy（ObjectType に仮設種別）で出力 → Archicadではオブジェクトになる
- IfcPresentationLayerAssignment でレイヤー名を付与 → IFC変換設定でArchicadのレイヤーに対応付け
- 独自プロパティセット「KS_仮設共通」に区分・仕様・設置期間 → Archicadのプロパティ/一覧表で集計できる
- 建地は IfcBuildingElementProxyType + MappedItem でジオメトリを共有し、ファイルを軽くする
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import ifcopenshell
import ifcopenshell.api.aggregate
import ifcopenshell.api.context
import ifcopenshell.api.geometry
import ifcopenshell.api.layer
import ifcopenshell.api.project
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.style
import ifcopenshell.api.type
import ifcopenshell.api.unit

api = ifcopenshell.api

from . import geometry as g
from .model import Layout

PSET_NAME = "KS_仮設共通"

# レイヤー名（社内のArchicadテンプレートのレイヤー名に合わせて変更する）
LAYERS = {
    "bldg": "仮設-00_計画建物(参考)",
    "scaffold": "仮設-10_足場",
    "sheet": "仮設-11_養生シート",
    "fence": "仮設-20_仮囲い",
    "gate": "仮設-21_ゲート",
    "crane": "仮設-30_揚重機",
    "radius": "仮設-31_作業半径",
    "office": "仮設-40_仮設建物",
}

# (R, G, B, 透明度)
COLORS = {
    "bldg": (0.75, 0.75, 0.75, 0.6),
    "scaffold": (0.85, 0.45, 0.10, 0.0),
    "sheet": (0.20, 0.55, 0.30, 0.6),
    "fence": (0.85, 0.85, 0.80, 0.0),
    "gate": (0.20, 0.35, 0.70, 0.0),
    "crane": (0.95, 0.75, 0.10, 0.0),
    "radius": (0.95, 0.75, 0.10, 0.8),
    "office": (0.40, 0.60, 0.85, 0.0),
}

POST_RADIUS = 0.02425      # φ48.6
PLATFORM_T = 0.04
FENCE_T = 0.05
GATE_T = 0.10
SHEET_T = 0.01


class IfcBuilder:
    def __init__(self, project_name: str, project_code: str = ""):
        self.f = api.project.create_file(version="IFC4")
        f = self.f
        self.project = api.root.create_entity(f, ifc_class="IfcProject", name=project_name)
        if project_code:
            self.project.LongName = project_code
        api.unit.assign_unit(f, length={"is_metric": True, "raw": "METERS"},
                             area={"is_metric": True, "raw": "METERS"},
                             volume={"is_metric": True, "raw": "METERS"})
        model = api.context.add_context(f, context_type="Model")
        self.body = api.context.add_context(f, context_type="Model", context_identifier="Body",
                                            target_view="MODEL_VIEW", parent=model)
        self.site = api.root.create_entity(f, ifc_class="IfcSite", name="敷地")
        self.building = api.root.create_entity(f, ifc_class="IfcBuilding", name="仮設計画")
        self.storey = api.root.create_entity(f, ifc_class="IfcBuildingStorey", name="GL")
        self.storey.Elevation = 0.0
        api.aggregate.assign_object(f, products=[self.site], relating_object=self.project)
        api.aggregate.assign_object(f, products=[self.building], relating_object=self.site)
        api.aggregate.assign_object(f, products=[self.storey], relating_object=self.building)
        for p in (self.site, self.building, self.storey):
            api.geometry.edit_object_placement(f, product=p)
        self.code = project_code
        self._layers: dict[str, object] = {}
        self._styles: dict[str, object] = {}
        self.counts: dict[str, int] = {}

    # ------------------------------------------------------------ 低レベル
    def _layer(self, key):
        if key not in self._layers:
            self._layers[key] = api.layer.add_layer(self.f, name=LAYERS[key])
        return self._layers[key]

    def _style(self, key):
        if key not in self._styles:
            r, gg, b, t = COLORS[key]
            st = api.style.add_style(self.f, name=LAYERS[key])
            api.style.add_surface_style(
                self.f, style=st, ifc_class="IfcSurfaceStyleShading",
                attributes={"SurfaceColour": {"Name": None, "Red": r, "Green": gg, "Blue": b},
                            "Transparency": t})
            self._styles[key] = st
        return self._styles[key]

    def _pt3(self, x, y, z):
        return self.f.createIfcCartesianPoint((float(x), float(y), float(z)))

    def _solid_polygon(self, pts: g.Polygon, height: float, z0: float = 0.0):
        f = self.f
        if g.signed_area(pts) < 0:
            pts = list(reversed(pts))
        plist = [f.createIfcCartesianPoint((float(x), float(y))) for x, y in pts + [pts[0]]]
        prof = f.createIfcArbitraryClosedProfileDef("AREA", None, f.createIfcPolyline(plist))
        pos = f.createIfcAxis2Placement3D(self._pt3(0, 0, z0), None, None)
        return f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection((0.0, 0.0, 1.0)), float(height))

    def _solid_circle(self, radius: float, height: float, center=(0.0, 0.0), z0: float = 0.0):
        f = self.f
        p2 = f.createIfcAxis2Placement2D(f.createIfcCartesianPoint((float(center[0]), float(center[1]))), None)
        prof = f.createIfcCircleProfileDef("AREA", None, p2, float(radius))
        pos = f.createIfcAxis2Placement3D(self._pt3(0, 0, z0), None, None)
        return f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection((0.0, 0.0, 1.0)), float(height))

    def _rep(self, items, key):
        rep = self.f.createIfcShapeRepresentation(self.body, "Body", "SweptSolid", items)
        api.style.assign_representation_styles(self.f, shape_representation=rep, styles=[self._style(key)])
        api.layer.assign_layer(self.f, items=[rep], layer=self._layer(key))
        return rep

    def _place(self, product, x=0.0, y=0.0, z=0.0):
        m = np.eye(4)
        m[:3, 3] = (x, y, z)
        api.geometry.edit_object_placement(self.f, product=product, matrix=m)

    def element(self, name: str, object_type: str, key: str, items=None, props: dict | None = None,
                at=(0.0, 0.0, 0.0), ptype=None):
        f = self.f
        el = api.root.create_entity(f, ifc_class="IfcBuildingElementProxy", name=name,
                                    predefined_type="USERDEFINED")
        api.spatial.assign_container(f, products=[el], relating_structure=self.storey)
        self._place(el, *at)
        if ptype is not None:
            api.type.assign_type(f, related_objects=[el], relating_type=ptype)
        else:
            api.geometry.assign_representation(f, product=el, representation=self._rep(items, key))
        el.ObjectType = object_type  # assign_type が上書きするので最後に設定
        pset = api.pset.add_pset(f, product=el, name=PSET_NAME)
        base = {"仮設区分": object_type, "計画ID": self.code, "自動生成": True}
        api.pset.edit_pset(f, pset=pset, properties={**base, **(props or {})})
        self.counts[object_type] = self.counts.get(object_type, 0) + 1
        return el

    def element_type(self, name: str, object_type: str, key: str, items):
        t = api.root.create_entity(self.f, ifc_class="IfcBuildingElementProxyType", name=name,
                                   predefined_type="USERDEFINED")
        t.ElementType = object_type
        api.geometry.assign_representation(self.f, product=t, representation=self._rep(items, key))
        return t

    def write(self, path: Path):
        self.f.write(str(path))


def _phase_props(ph: dict | None) -> dict:
    ph = ph or {}
    return {k2: ph[k1] for k1, k2 in (("start", "設置開始"), ("end", "設置終了")) if k1 in ph}


def _band(a: g.Point, b: g.Point, t: float) -> g.Polygon:
    """線分 a-b を中心に厚さ t の長方形。"""
    L = g.dist(a, b)
    nx, ny = -(b[1] - a[1]) / L * t / 2, (b[0] - a[0]) / L * t / 2
    return [(a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny), (b[0] - nx, b[1] - ny), (a[0] - nx, a[1] - ny)]


def build_ifc(lay: Layout, path: Path) -> dict[str, int]:
    spec = lay.spec
    b = IfcBuilder(spec["project"]["name"], spec["project"].get("code", ""))

    bd = spec["building"]
    b.element(bd["name"], "計画建物(参考)", "bldg", [b._solid_polygon(lay.building, bd["height"])],
              {"仕様": f"{bd.get('floors', '-')}階 H={bd['height']}m"})

    sc = lay.scaffold
    if sc:
        s = spec["scaffold"]
        common = {"仕様": s["type"], **_phase_props(s.get("phase"))}
        post_t = b.element_type("足場_建地", "足場_建地", "scaffold",
                                [b._solid_circle(POST_RADIUS, sc.total_height)])
        for i, (x, y) in enumerate(sc.posts):
            b.element(f"建地-{i + 1:04d}", "足場_建地", "scaffold", props=common, at=(x, y, 0.0), ptype=post_t)
        for fi, face in enumerate(sc.faces):
            (ia, ib), (oa, ob) = face.inner, face.outer
            quad = [ia, ib, ob, oa]
            for li, z in enumerate(sc.platform_levels):
                b.element(f"作業床-{face.label}-{li + 1:02d}段", "足場_作業床", "scaffold",
                          [b._solid_polygon(quad, PLATFORM_T, z - PLATFORM_T)],
                          {**common, "足場面": face.label, "段": li + 1})
            b.element(f"養生シート-{face.label}", "足場_養生シート", "sheet",
                      [b._solid_polygon(_band(oa, ob, SHEET_T), sc.total_height)],
                      {**common, "足場面": face.label,
                       "面積": round(face.length_outer * sc.total_height, 2)})

    fc = lay.fence
    if fc:
        ph = _phase_props(spec["fence"].get("phase"))
        for i, seg in enumerate(fc.segments):
            if g.dist(seg.a, seg.b) < 1e-3:
                continue
            b.element(f"仮囲い-{i + 1:03d}", "仮囲い", "fence",
                      [b._solid_polygon(_band(seg.a, seg.b, FENCE_T), fc.height)],
                      {"仕様": f"{fc.panel_type} H={fc.height}m", "延長": round(g.dist(seg.a, seg.b), 2),
                       "辺番号": seg.edge, **ph})
        for i, gt in enumerate(fc.gates):
            b.element(f"{gt.type}-{i + 1}", "ゲート", "gate",
                      [b._solid_polygon(_band(gt.a, gt.b, GATE_T), fc.height)],
                      {"仕様": f"{gt.type} W={gt.width}m", "辺番号": gt.edge, **ph})

    cx, cy = g.centroid(lay.building)
    for c in lay.cranes:
        x, y = c["position"]
        props = {"仕様": c["type"], "作業半径": c["max_radius"], **_phase_props(c.get("phase"))}
        if c["type"] == "タワークレーン":
            ang = math.atan2(cy - y, cx - x)
            ux, uy = math.cos(ang), math.sin(ang)
            jib = [(x - uy * 0.75 - ux * c["jib_length"] * 0.25, y + ux * 0.75 - uy * c["jib_length"] * 0.25),
                   (x - uy * 0.75 + ux * c["jib_length"], y + ux * 0.75 + uy * c["jib_length"]),
                   (x + uy * 0.75 + ux * c["jib_length"], y - ux * 0.75 + uy * c["jib_length"]),
                   (x + uy * 0.75 - ux * c["jib_length"] * 0.25, y - ux * 0.75 - uy * c["jib_length"] * 0.25)]
            items = [b._solid_polygon(g.rect((x - 1.0, y - 1.0), 2.0, 2.0), c["mast_height"]),
                     b._solid_polygon(jib, 1.5, c["mast_height"])]
            props["マスト高さ"] = c["mast_height"]
            props["ジブ長さ"] = c["jib_length"]
        else:
            items = [b._solid_polygon(g.rect((x - 1.5, y - 4.0), 3.0, 8.0), 3.5)]
        b.element(c["name"], c["type"], "crane", items, props)
        b.element(f"{c['name']}_作業半径", "作業半径", "radius",
                  [b._solid_circle(c["max_radius"], 0.02, (x, y), 0.01)], {"作業半径": c["max_radius"]})

    for o in lay.offices:
        b.element(o["name"], "仮設建物", "office", [b._solid_polygon(o["polygon"], o["height"])],
                  {"仕様": f"{o['floors']}階建 {o['width']}×{o['depth']}m",
                   "延床面積": round(o["width"] * o["depth"] * o["floors"], 2), **_phase_props(o.get("phase"))})

    b.write(path)
    return b.counts
