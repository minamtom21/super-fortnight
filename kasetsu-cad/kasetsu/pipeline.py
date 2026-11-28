"""仕様JSON 1件を処理して成果物一式を出力する。"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from . import quantities
from .checks import ERROR, run_checks, summarize
from .ifc_builder import build_ifc
from .model import SpecError, build_layout, load_spec
from .plan_svg import render
from .simple import SimpleInputError, expand


def safe_stem(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_") or "kasetsu"


def generate(spec_src, out_dir: str | Path, stem: str | None = None) -> dict:
    """成果物を out_dir に書き出し、結果サマリ（report.json と同じ内容）を返す。

    仕様が不正な場合は IFC を作らず status=invalid を返す。
    チェックで ERROR があっても IFC は作る（担当者が見て直すため）が status=needs_fix になる。
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    mode = "detailed"
    try:
        if isinstance(spec_src, (str, Path)):
            spec_src = json.loads(Path(spec_src).read_text(encoding="utf-8"))
        if is_simple_input(spec_src):
            spec_src, _ = expand(spec_src)  # 自動配置のエラーは下のチェックでも検出される
            mode = "simple"
        spec = load_spec(spec_src)
    except (SpecError, SimpleInputError) as e:
        stem = stem or "invalid_spec"
        report = {"status": "invalid", "generated_at": started, "spec_errors": e.messages, "files": {}}
        (out / f"{stem}_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report

    stem = stem or safe_stem(spec["project"].get("code") or spec["project"]["name"])
    lay = build_layout(spec)
    findings = run_checks(lay)
    rows = quantities.compute(lay)

    files = {"ifc": f"{stem}.ifc", "quantities": f"{stem}_数量.csv", "plan": f"{stem}_平面.svg",
             "spec": f"{stem}_spec.json", "report": f"{stem}_report.json"}
    # 展開・既定値補完後の仕様。担当者が手直しして再投入できる
    (out / files["spec"]).write_text(json.dumps(spec_src, ensure_ascii=False, indent=2), encoding="utf-8")
    counts = build_ifc(lay, out / files["ifc"])
    quantities.write_csv(rows, out / files["quantities"])
    render(lay, findings, out / files["plan"])

    summary = summarize(findings)
    report = {
        "status": "needs_fix" if summary[ERROR] else "ok",
        "generated_at": started,
        "input_mode": mode,
        "project": spec["project"],
        "summary": summary,
        "findings": [x.to_dict() for x in findings],
        "element_counts": counts,
        "quantities": rows,
        "files": files,
    }
    (out / files["report"]).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def is_simple_input(d: dict) -> bool:
    """Copilot Studio からの簡易入力か（schema_version を持たず site_width を持つ）。"""
    return isinstance(d, dict) and "schema_version" not in d and "site_width" in d
