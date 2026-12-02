"""溯源信息：SHA-256、算法版本、配置哈希。保证分析可复现。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.config import AppConfig


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def config_hash(cfg: AppConfig) -> str:
    payload = json.dumps(cfg.raw, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_provenance(source_path: str | Path | None, cfg: AppConfig) -> dict:
    prov = {
        "calibration_version": cfg.calibration_version,
        "cleaning_version": cfg.cleaning_version,
        "features_version": cfg.features_version,
        "algorithm_version": cfg.algorithm_version,
        "config_hash": config_hash(cfg),
        "source_sha256": sha256_file(source_path) if source_path else None,
    }
    return prov
