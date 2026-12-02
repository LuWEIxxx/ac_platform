"""活性炭数据采集、处理分析与预测一体化平台 - 主入口。

运行方式（在 ac_platform 目录下）：
    python main.py
或直接：
    python -m app.ui.main_window
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.ui.main_window import main

if __name__ == "__main__":
    main()
