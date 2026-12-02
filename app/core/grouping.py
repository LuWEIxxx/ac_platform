"""组级汇总与 30g 平台电导率质量校正。

组均值以曲线为单位（不拼接采样点）。
质量校正按"同碘值"拟合，每个质量水平先取均值；线性/幂模型按 R2 优势 0.02 选择。
支持预配置模型（历史拟合快照）+ 现场拟合两种模式（用户确认：预配置 + 保留修改接口）。
"""
from __future__ import annotations

import math
import statistics
from collections import defaultdict

from app.config import AppConfig
from app.core.features import linear_regression

GROUP_FIELDS = [
    "rho_span", "rho_50", "rho_80", "v_20_80", "k_eff", "k_eff_r2", "sigma_plateau",
    "rho_min", "rho_max",
]


def _mean(values):
    values = list(values)
    return statistics.fmean(values) if values else None


def _stdev(values):
    values = list(values)
    return statistics.stdev(values) if len(values) >= 2 else 0.0 if values else None


def summarize_group(records: list[dict]) -> dict:
    """按重复组汇总：忽略 null 后计算均值和样本标准差。"""
    summary: dict = {"n_files": len(records)}
    for key in GROUP_FIELDS:
        values = [r[key] for r in records if r.get(key) is not None]
        if values:
            summary[f"{key}_mean"] = _mean(values)
            summary[f"{key}_sd"] = _stdev(values)
    if records and all(r.get("mass_ref_g") is not None for r in records):
        summary["mass_ref_mean_g"] = _mean(r["mass_ref_g"] for r in records)
    corr = [r["sigma_plateau_corr_30g"] for r in records if r.get("sigma_plateau_corr_30g") is not None]
    if corr:
        summary["sigma_plateau_corr_30g_mean"] = _mean(corr)
        summary["sigma_plateau_corr_30g_sd"] = _stdev(corr)
    return summary


def summarize_by(records: list[dict], key_fn) -> list[dict]:
    """通用分组汇总。key_fn(record) -> 分组键。"""
    groups: dict = defaultdict(list)
    for record in records:
        groups[key_fn(record)].append(record)
    return [
        {"group_key": key, **summarize_group(members)}
        for key, members in sorted(groups.items(), key=lambda kv: str(kv[0]))
    ]


def fit_mass_models(records: list[dict], cfg: AppConfig) -> list[dict]:
    """按碘值拟合质量模型（每个不同质量水平先取 sigma_plateau 均值）。

    与 analyze_cleaned_fingerprint.fit_mass_models 一致。
    """
    models = []
    by_iodine: dict = defaultdict(list)
    for record in records:
        by_iodine[record.get("iodine")].append(record)

    for iodine, iodine_records in sorted(by_iodine.items(), key=lambda kv: kv[0] or 0):
        by_mass: dict = defaultdict(list)
        for record in iodine_records:
            if record.get("sigma_plateau") is not None and record.get("mass_ref_g") is not None:
                by_mass[record["mass_ref_g"]].append(record["sigma_plateau"])
        points = sorted((mass, _mean(values)) for mass, values in by_mass.items())
        if len(points) < cfg.mass_correction.minimum_distinct_mass_points_to_fit:
            models.append({
                "iodine": iodine,
                "mass_points": len(points),
                "recommended_model": None,
                "linear_intercept": None, "linear_slope": None, "linear_r2": None,
                "power_coefficient": None, "power_exponent": None, "power_r2": None,
            })
            continue

        masses = [item[0] for item in points]
        plateaus = [item[1] for item in points]
        linear = linear_regression(masses, plateaus)
        power_fit = linear_regression(
            [math.log(value) for value in masses],
            [math.log(value) for value in plateaus],
        )
        recommended = (
            "power" if power_fit["r2"] > linear["r2"] + cfg.mass_correction.select_power_if_r2_advantage_gt
            else "linear"
        )
        models.append({
            "iodine": iodine,
            "mass_points": len(points),
            "recommended_model": recommended,
            "linear_intercept": linear["intercept"],
            "linear_slope": linear["slope"],
            "linear_r2": linear["r2"],
            "power_coefficient": math.exp(power_fit["intercept"]),
            "power_exponent": power_fit["slope"],
            "power_r2": power_fit["r2"],
        })
    return models


def apply_mass_correction(records: list[dict], models: list[dict], cfg: AppConfig) -> None:
    """就地写入 sigma_plateau_corr_30g。模型不可用时为 None。"""
    by_iodine = {model["iodine"]: model for model in models}
    reference = cfg.mass_correction.reference_mass_g
    for record in records:
        model = by_iodine.get(record.get("iodine"))
        if model is None or model.get("recommended_model") is None or record.get("sigma_plateau") is None:
            record["sigma_plateau_corr_30g"] = None
            continue
        if model["recommended_model"] == "power":
            record["sigma_plateau_corr_30g"] = record["sigma_plateau"] * (
                reference / record["mass_ref_g"]) ** model["power_exponent"]
        else:
            record["sigma_plateau_corr_30g"] = record["sigma_plateau"] - model["linear_slope"] * (
                record["mass_ref_g"] - reference)


def load_preset_mass_models(path) -> list[dict]:
    """从预配置 JSON 加载历史拟合快照（修改接口：替换此文件即可更新模型）。"""
    import json
    from pathlib import Path
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("mass_correction_models", [])
    return data
