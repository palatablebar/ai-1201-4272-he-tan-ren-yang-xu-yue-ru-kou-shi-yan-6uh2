"""从项目根目录直接运行随附业务台账的回归测试。"""

from pathlib import Path
import sys


source = str(Path(__file__).resolve().parents[1] / "src")
if source not in sys.path:
    sys.path.insert(0, source)
