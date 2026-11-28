"""使い方: python -m kasetsu 仕様.json -o 出力フォルダ"""
from __future__ import annotations

import argparse
import sys

from .pipeline import generate


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="kasetsu", description="仮設計画 仕様JSON → IFC/数量/平面図")
    ap.add_argument("spec", help="仕様JSONファイル")
    ap.add_argument("-o", "--out", default="out", help="出力フォルダ（既定: out）")
    a = ap.parse_args(argv)
    r = generate(a.spec, a.out)
    if r["status"] == "invalid":
        print("仕様JSONにエラーがあります:", file=sys.stderr)
        for m in r["spec_errors"]:
            print("  -", m, file=sys.stderr)
        return 2
    print(f"状態: {r['status']}  エラー{r['summary']['ERROR']} / 注意{r['summary']['WARNING']}")
    for x in r["findings"]:
        print(f"  [{x['level']}] {x['message']}")
    print("出力:", ", ".join(r["files"].values()), f"→ {a.out}/")
    return 1 if r["status"] == "needs_fix" else 0
