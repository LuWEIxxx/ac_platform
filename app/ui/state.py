"""共享应用状态：配置、数据目录、采集点缓存、最近分析结果。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app.config import AppConfig, load_config


@dataclass
class AppState:
    cfg: AppConfig = field(default_factory=load_config)
    data_dir: Path = field(default_factory=lambda: Path("data"))
    # 采集页 -> 分析页传递
    last_live_points: list = field(default_factory=list)
    last_live_effective_mass: float | None = None
    last_live_meta: dict = field(default_factory=dict)
    # 批量分析缓存（组汇总/预测页用）
    batch_records: list = field(default_factory=list)

    def set_data_dir(self, path: str | Path) -> None:
        self.data_dir = Path(path)
        self.data_dir.mkdir(parents=True, exist_ok=True)
