"""组合词条按业务域和有效期解析，再沿别名展开。"""

from .service import apply_patch, evaluate

__all__ = ("apply_patch", "evaluate")
