"""稳定分槽并保留一部分原线下入口流量"""

from .service import apply_patch, evaluate

__all__ = ("apply_patch", "evaluate")
