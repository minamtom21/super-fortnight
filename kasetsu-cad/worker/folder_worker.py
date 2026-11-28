"""フォルダ監視ワーカー：inbox の依頼JSONを処理して outbox に成果物を出す。

想定構成（ファイアウォール開放不要）:
  Copilot Studio → Power Automate →「SharePoint: ファイルの作成」で 依頼/inbox/<依頼ID>.json
  → OneDrive同期で生成PCのローカルフォルダに届く → 本ワーカーが処理
  → 依頼/outbox/<依頼ID>/ に IFC・数量CSV・平面SVG・report.json → OneDrive同期でSharePointへ
  → Power Automate「ファイルが作成されたとき（report.json）」で Teams に結果を通知

使い方:
  python worker/folder_worker.py --root "C:/Users/xxx/OneDrive - 会社/仮設計画依頼"          # 常駐
  python worker/folder_worker.py --root ./queue --once                                    # 1回だけ
"""
from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kasetsu.pipeline import generate, safe_stem  # noqa: E402

SETTLE_SECONDS = 5  # 同期途中のファイルを掴まないよう、更新から一定時間経ったものだけ処理
log = logging.getLogger("kasetsu.worker")


def ensure_dirs(root: Path) -> dict[str, Path]:
    d = {k: root / k for k in ("inbox", "outbox", "processed", "failed")}
    for p in d.values():
        p.mkdir(parents=True, exist_ok=True)
    return d


def process_one(path: Path, dirs: dict[str, Path]) -> dict:
    stem = safe_stem(path.stem)
    out = dirs["outbox"] / stem
    try:
        report = generate(path, out, stem=stem)
    except Exception as e:  # 想定外の例外も report.json にして利用者へ返す
        log.exception("生成失敗: %s", path.name)
        out.mkdir(parents=True, exist_ok=True)
        report = {"status": "failed", "error": f"{type(e).__name__}: {e}", "files": {}}
        (out / f"{stem}_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    dest = dirs["processed"] if report["status"] in ("ok", "needs_fix") else dirs["failed"]
    shutil.move(str(path), str(dest / path.name))
    log.info("%s → %s", path.name, report["status"])
    return report


def scan(dirs: dict[str, Path], settle: float = SETTLE_SECONDS) -> list[dict]:
    now = time.time()
    results = []
    for p in sorted(dirs["inbox"].glob("*.json")):
        if now - p.stat().st_mtime < settle:
            continue
        results.append(process_one(p, dirs))
    return results


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="仮設計画 自動作成ワーカー（フォルダ監視）")
    ap.add_argument("--root", required=True, help="inbox/outbox を置くフォルダ（OneDrive同期フォルダ推奨）")
    ap.add_argument("--once", action="store_true", help="1回だけ処理して終了")
    ap.add_argument("--interval", type=float, default=10.0, help="監視間隔（秒）")
    ap.add_argument("--settle", type=float, default=SETTLE_SECONDS, help="更新後この秒数経ったファイルだけ処理")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    dirs = ensure_dirs(Path(a.root))
    if a.once:
        scan(dirs, a.settle)
        return 0
    log.info("監視開始: %s", dirs["inbox"])
    while True:
        try:
            scan(dirs, a.settle)
        except Exception:
            log.exception("スキャン中にエラー")
        time.sleep(a.interval)


if __name__ == "__main__":
    raise SystemExit(main())
