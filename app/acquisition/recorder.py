"""实验记录器：原始 CSV（历史兼容格式）+ run_meta.json（schema 1.0）。

- 原始 CSV：GBK 编码，首行参考质量，表头与历史一致（时间,电阻,重量,距离,密度,电导率,温度,湿度）
- 密度/电导率列按无形变修正口径计算（deformation=0, offset 769），仅供审计
- 停止记录后冻结文件并计算 SHA-256，写派生 run_meta.json
"""
from __future__ import annotations

import csv
import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.config import AppConfig

CSV_HEADER = ["时间", "电阻", "重量", "距离", "密度", "电导率", "温度", "湿度"]


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class RunRecorder:
    """一次 run 的落盘管理。"""

    def __init__(self, data_dir: str | Path, meta: dict, cfg: AppConfig):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.cfg = cfg
        self.meta = {
            "schema_version": "1.0",
            "run_id": meta.get("run_id") or str(uuid.uuid4()),
            "sample_id": meta.get("sample_id", ""),
            "material_domain": meta.get("material_domain", "columnar_carbon"),
            "particle_size_mm": meta.get("particle_size_mm"),
            "iodine_reference": meta.get("iodine_reference"),
            "mass_level": meta.get("mass_level"),
            "replicate": meta.get("replicate"),
            "metadata_mass_g": float(meta["metadata_mass_g"]),
            "effective_mass_g": float(meta.get("effective_mass_g", meta["metadata_mass_g"])),
            "mass_override_reason": meta.get("mass_override_reason"),
            "sampling_interval_ms": meta.get("sampling_interval_ms", 100),
            "motor_speed_mm_s": meta.get("motor_speed_mm_s", 0.5),
            "started_at": _now_iso(),
            "operator": meta.get("operator", ""),
            "is_calibration_sample": bool(meta.get("is_calibration_sample", False)),
            "calibration_version": cfg.calibration_version,
            "algorithm_version": cfg.features_version,
        }
        stem = meta.get("filename") or f"run_{self.meta['run_id'][:8]}"
        self.csv_path = self.data_dir / f"{stem}.csv"
        self.meta_path = self.data_dir / f"{stem}_meta.json"
        self._file = None
        self._writer = None
        self.n_points = 0

    def start(self) -> Path:
        with self.csv_path.open("w", newline="", encoding="gbk") as f:
            writer = csv.writer(f)
            writer.writerow(["参考质量", f"{self.meta['metadata_mass_g']:.1f}"])
            writer.writerow(CSV_HEADER)
        self._file = self.csv_path.open("a", newline="", encoding="gbk")
        self._writer = csv.writer(self._file)
        return self.csv_path

    def append_point(self, timestamp: str, resistance: float, weight: float,
                     distance: float, temperature=None, humidity=None) -> None:
        if self._writer is None:
            raise RuntimeError("记录未开始")
        # 审计用密度/电导率（无形变修正；正式分析由 core 重算）
        density = self.cfg.geometry.recalc_density(self.meta["effective_mass_g"], distance)
        conductivity = self.cfg.geometry.recalc_conductivity(distance, resistance)
        self._writer.writerow([
            timestamp, f"{resistance:g}", f"{weight:.1f}", f"{distance:g}",
            f"{density:.4f}", f"{conductivity:.4f}",
            "" if temperature is None else int(temperature),
            "" if humidity is None else int(humidity),
        ])
        self.n_points += 1

    def finish(self, status: str = "stopped") -> dict:
        """停止记录：关闭文件、计算 SHA-256、写元数据 JSON。"""
        if self._file:
            self._file.close()
            self._file = None
            self._writer = None
        sha = hashlib.sha256(self.csv_path.read_bytes()).hexdigest() if self.csv_path.exists() else None
        self.meta.update({
            "finished_at": _now_iso(),
            "status": status,
            "n_points": self.n_points,
            "source_sha256": sha,
        })
        self.meta_path.write_text(
            json.dumps(self.meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return dict(self.meta)
