"""仮設計画の平面プレビュー（SVG）。Teams通知・レビュー用。外部依存なし。"""
from __future__ import annotations

from html import escape
from pathlib import Path

from . import geometry as g
from .checks import ERROR, WARNING, Finding
from .model import Layout

SCALE = 12.0   # px / m
MARGIN = 40.0


def render(lay: Layout, findings: list[Finding], path: Path) -> None:
    pts = list(lay.site) + [p for c in lay.cranes for p in _circle_bbox(c["position"], c["max_radius"])]
    minx, maxx = min(p[0] for p in pts), max(p[0] for p in pts)
    miny, maxy = min(p[1] for p in pts), max(p[1] for p in pts)
    w = (maxx - minx) * SCALE + MARGIN * 2
    h_plan = (maxy - miny) * SCALE + MARGIN * 2
    issues = [x for x in findings if x.level in (ERROR, WARNING)]
    legend_h = 150 + 18 * len(issues)
    h = h_plan + legend_h

    def tx(p):  # Y軸反転（北が上）
        return (MARGIN + (p[0] - minx) * SCALE, MARGIN + (maxy - p[1]) * SCALE)

    def poly(points, cls):
        s = " ".join(f"{x:.1f},{y:.1f}" for x, y in map(tx, points))
        return f'<polygon points="{s}" class="{cls}"/>'

    def line(a, b, cls):
        (x1, y1), (x2, y2) = tx(a), tx(b)
        return f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" class="{cls}"/>'

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.0f}" height="{h:.0f}" '
           f'viewBox="0 0 {w:.0f} {h:.0f}" font-family="sans-serif">',
           "<style>"
           ".site{fill:#fafaf7;stroke:#333;stroke-width:1.5;stroke-dasharray:8 4}"
           ".radius{fill:#f2c01a;fill-opacity:.10;stroke:#d9a400;stroke-width:1;stroke-dasharray:4 3}"
           ".bldg{fill:#c8c8c8;stroke:#555;stroke-width:1.5}"
           ".scaf{fill:#e07a1f;fill-opacity:.35;stroke:#c05a00;stroke-width:1}"
           ".fence{stroke:#666;stroke-width:3}"
           ".gate{stroke:#2f5bb3;stroke-width:6}"
           ".office{fill:#6699d9;fill-opacity:.7;stroke:#2a4f8a;stroke-width:1}"
           ".crane{fill:#f2c01a;stroke:#7a5a00;stroke-width:1.5}"
           ".lbl{font-size:11px;fill:#222}.ttl{font-size:15px;font-weight:bold}"
           ".err{font-size:12px;fill:#b00020}.warn{font-size:12px;fill:#9a6200}.note{font-size:11px;fill:#555}"
           "</style>",
           f'<rect width="{w:.0f}" height="{h:.0f}" fill="#fff"/>']
    for c in lay.cranes:
        (x, y) = tx(c["position"])
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{c["max_radius"] * SCALE:.1f}" class="radius"/>')
    out.append(poly(lay.site, "site"))
    if lay.scaffold:
        sc = lay.scaffold
        # 外側ポリゴンから内側を抜いた帯
        o = " ".join(f"{x:.1f},{y:.1f}" for x, y in map(tx, sc.outer))
        i = " ".join(f"{x:.1f},{y:.1f}" for x, y in map(tx, sc.inner))
        out.append(f'<path d="M{o}Z M{i}Z" fill-rule="evenodd" class="scaf"/>')
    out.append(poly(lay.building, "bldg"))
    bx, by = tx(g.centroid(lay.building))
    out.append(f'<text x="{bx:.1f}" y="{by:.1f}" text-anchor="middle" class="lbl">'
               f'{escape(lay.spec["building"]["name"])}</text>')
    if lay.fence:
        out += [line(s.a, s.b, "fence") for s in lay.fence.segments]
        for gt in lay.fence.gates:
            out.append(line(gt.a, gt.b, "gate"))
            mx, my = tx(g.lerp(gt.a, gt.b, 0.5))
            out.append(f'<text x="{mx:.1f}" y="{my - 8:.1f}" text-anchor="middle" class="lbl">'
                       f'{escape(gt.type)} W{gt.width:g}</text>')
    for o_ in lay.offices:
        out.append(poly(o_["polygon"], "office"))
        ox, oy = tx(g.centroid(o_["polygon"]))
        out.append(f'<text x="{ox:.1f}" y="{oy + 4:.1f}" text-anchor="middle" class="lbl">{escape(o_["name"])}</text>')
    for c in lay.cranes:
        x, y = tx(c["position"])
        out.append(f'<rect x="{x - 6:.1f}" y="{y - 6:.1f}" width="12" height="12" class="crane"/>')
        out.append(f'<text x="{x + 9:.1f}" y="{y - 8:.1f}" class="lbl">{escape(c["name"])} R={c["max_radius"]:g}m</text>')
    # 方位
    out.append(f'<text x="{w - 30:.0f}" y="30" class="ttl" text-anchor="middle">N</text>'
               f'<path d="M{w - 30:.0f},36 l-7,22 l7,-6 l7,6z" fill="#333"/>')
    # 凡例・チェック結果
    y0 = h_plan + 10
    out.append(f'<text x="{MARGIN}" y="{y0 + 10:.0f}" class="ttl">{escape(lay.spec["project"]["name"])}'
               f'　仮設計画（自動生成・要確認）</text>')
    out.append(f'<text x="{MARGIN}" y="{y0 + 32:.0f}" class="note">凡例：灰=計画建物　橙=足場　'
               f'灰線=仮囲い　青線=ゲート　青=仮設建物　黄=揚重機/作業半径　　縮尺 1m={SCALE:g}px</text>')
    yy = y0 + 58
    if not issues:
        out.append(f'<text x="{MARGIN}" y="{yy:.0f}" class="note">自動チェック：指摘なし</text>')
    for x in issues:
        cls = "err" if x.level == ERROR else "warn"
        mark = "■エラー" if x.level == ERROR else "▲注意"
        out.append(f'<text x="{MARGIN}" y="{yy:.0f}" class="{cls}">{mark}　{escape(x.message)}</text>')
        yy += 18
    out.append(f'<text x="{MARGIN}" y="{yy + 14:.0f}" class="note">※自動生成の検討用モデルです。'
               f'施工計画・構造計算・法令確認は担当者が必ず行ってください。</text>')
    out.append("</svg>")
    path.write_text("\n".join(out), encoding="utf-8")


def _circle_bbox(p, r):
    return [(p[0] - r, p[1] - r), (p[0] + r, p[1] + r)]
