"""仮設計画 自動作成エンジン（仕様JSON → IFC / 数量CSV / 平面SVG / チェック結果）。"""
from .pipeline import generate

__all__ = ["generate"]
__version__ = "0.1.0"
