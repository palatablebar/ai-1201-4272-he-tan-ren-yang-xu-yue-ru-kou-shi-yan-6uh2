"""维护倒排索引，并把业务域的独立召回与词语召回做秩融合。"""

from .service import apply_patch, evaluate

__all__ = ("apply_patch", "evaluate")
