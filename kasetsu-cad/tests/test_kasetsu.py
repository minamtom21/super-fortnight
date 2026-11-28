import json
import os
import shutil
import sys
from pathlib import Path

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.validate
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kasetsu import geometry as g  # noqa: E402
from kasetsu.checks import run_checks  # noqa: E402
from kasetsu.model import build_layout, load_spec  # noqa: E402
from kasetsu.pipeline import generate  # noqa: E402
from kasetsu.simple import SimpleInputError, expand  # noqa: E402
from worker.folder_worker import ensure_dirs, scan  # noqa: E402

DETAILED = ROOT / "samples" / "office_6f.json"
SIMPLE = ROOT / "samples" / "simple_request.json"


def load(p):
    return json.loads(p.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 幾何
def test_offset_rectangle_both_orientations():
    sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
    for poly in (sq, list(reversed(sq))):
        out = g.offset_polygon(poly, 1.0)
        assert g.area(out) == pytest.approx(144.0)


def test_offset_l_shape_perimeter():
    # 凸角5・凹角1のL字：外周は (5-1)*2d 増える
    lshape = g.to_polygon(load(DETAILED)["building"]["footprint"])
    assert g.perimeter(g.offset_polygon(lshape, 1.2)) == pytest.approx(g.perimeter(lshape) + 8 * 1.2)


def test_polygons_overlap_touching_is_false():
    a = g.rect((0, 0), 5, 5)
    assert not g.polygons_overlap(a, g.rect((5, 0), 5, 5))
    assert g.polygons_overlap(a, g.rect((4, 4), 5, 5))
    assert g.polygons_overlap(a, g.rect((1, 1), 1, 1))  # 内包


# ---------------------------------------------------------------- 仕様・チェック
def test_schema_rejects_bad_spec(tmp_path):
    bad = load(DETAILED)
    bad["building"]["height"] = -1
    r = generate(bad, tmp_path)
    assert r["status"] == "invalid"
    assert any("building/height" in m for m in r["spec_errors"])
    assert not list(tmp_path.glob("*.ifc"))


def test_scaffold_quantities():
    lay = build_layout(load_spec(DETAILED))
    sc = lay.scaffold
    assert sc.lifts == 14                      # (22+1.5)/1.725 → 14段
    assert sc.total_height == pytest.approx(24.15)
    assert sum(f.length_outer for f in sc.faces) == pytest.approx(113.6)


def test_crane_reach_warning_detected():
    codes = {f.code for f in run_checks(build_layout(load_spec(DETAILED)))}
    assert "CRANE_REACH" in codes and "CRANE_OVERSAIL" in codes
    assert not any(c.startswith(("OFFICE_", "GATE_BLOCKED")) for c in codes)


def test_office_blocking_vehicle_gate_is_error():
    spec = load(DETAILED)
    spec["site_offices"][0]["position"] = [26, 1]   # 大型ゲート(x=26〜34)の正面
    codes = [f.code for f in run_checks(build_layout(load_spec(spec)))]
    assert "GATE_BLOCKED" in codes


def test_gate_outside_edge_is_error():
    spec = load(DETAILED)
    spec["fence"]["gates"][0]["position"] = 58.0
    codes = [f.code for f in run_checks(build_layout(load_spec(spec)))]
    assert "LAYOUT" in codes


# ---------------------------------------------------------------- 簡易入力・自動配置
def test_simple_expand_auto_layout_has_no_errors():
    spec, errs = expand(load(SIMPLE))
    assert errs == []
    assert len(spec["cranes"]) == 1 and len(spec["site_offices"]) == 1
    lay = build_layout(load_spec(spec))
    assert not [f for f in run_checks(lay) if f.level == "ERROR"]
    c = lay.cranes[0]
    far = max(g.dist(c["position"], t) for t in lay.building + lay.scaffold.outer)
    assert c["max_radius"] >= far


def test_simple_input_rejects_building_outside_site():
    s = load(SIMPLE)
    s["building_offset_x"] = 40
    with pytest.raises(SimpleInputError):
        expand(s)


# ---------------------------------------------------------------- IFC出力
@pytest.mark.parametrize("src", [DETAILED, SIMPLE])
def test_generate_valid_ifc(src, tmp_path):
    r = generate(src, tmp_path)
    assert r["status"] == "ok"
    f = ifcopenshell.open(str(tmp_path / r["files"]["ifc"]))
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, logger)
    assert logger.statements == []
    els = f.by_type("IfcBuildingElementProxy")
    assert all(e.ObjectType for e in els)
    settings = ifcopenshell.geom.settings()
    for e in els:
        ifcopenshell.geom.create_shape(settings, e)   # 例外が出なければ形状OK
    layers = {l.Name for l in f.by_type("IfcPresentationLayerAssignment")}
    assert {"仮設-10_足場", "仮設-20_仮囲い"} <= layers
    for key in ("quantities", "plan", "spec", "report"):
        assert (tmp_path / r["files"][key]).exists()
    # 展開後の仕様はそのまま再投入できる
    r2 = generate(tmp_path / r["files"]["spec"], tmp_path / "again")
    assert r2["status"] == "ok" and r2["input_mode"] == "detailed"


# ---------------------------------------------------------------- ワーカー
def test_folder_worker(tmp_path):
    dirs = ensure_dirs(tmp_path)
    shutil.copy(SIMPLE, dirs["inbox"] / "REQ-001.json")
    (dirs["inbox"] / "REQ-002.json").write_text('{"project_name": "x"}', encoding="utf-8")
    old = 1_000_000_000
    for p in dirs["inbox"].iterdir():
        os.utime(p, (old, old))
    results = scan(dirs)
    assert sorted(r["status"] for r in results) == ["invalid", "ok"]
    assert (dirs["outbox"] / "REQ-001" / "REQ-001.ifc").exists()
    assert (dirs["processed"] / "REQ-001.json").exists()
    assert (dirs["failed"] / "REQ-002.json").exists()
    assert (dirs["outbox"] / "REQ-002" / "REQ-002_report.json").exists()
