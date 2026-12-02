"""单曲线特征计算：rho_20/50/80（绝对+相对）、v_20_80、k_eff、平台电导率、sigma_at_density。

口径与 analyze_cleaned_fingerprint.calculate_file_metrics 一致：
- 首次向上穿越（采集顺序，不排序）+ 线性插值
- v_20_80 仅在 rho_80 > rho_20 时计算，不截断
- 平台 = 末尾 ceil(20%) 中位数
- k_eff = 0.05-0.15 MPa 内 ≥10 点 OLS 含截距
- sigma_at_density：同密度取均值 -> 升序 -> 精确匹配或线性插值，超范围返回 None
"""
from __future__ import annotations

import bisect
import math
import statistics
from collections import defaultdict

from app.config import AppConfig
from app.core.cleaning import CleanedPoint


def interpolate_crossing(x_values: list[float], y_values: list[float], threshold: float) -> float | None:
    for index in range(len(x_values) - 1):
        y1, y2 = y_values[index], y_values[index + 1]
        if y1 < threshold <= y2 and y2 > y1:
            fraction = (threshold - y1) / (y2 - y1)
            return x_values[index] + fraction * (x_values[index + 1] - x_values[index])
    return None


def interpolate_at_density(densities: list[float], conductivities: list[float], target: float) -> float | None:
    buckets: dict[float, list[float]] = defaultdict(list)
    for density, conductivity in zip(densities, conductivities):
        buckets[density].append(conductivity)
    pairs = sorted((density, statistics.fmean(values)) for density, values in buckets.items())
    if len(pairs) < 2 or not (pairs[0][0] <= target <= pairs[-1][0]):
        return None
    x_values = [item[0] for item in pairs]
    index = bisect.bisect_left(x_values, target)
    if index < len(pairs) and pairs[index][0] == target:
        return pairs[index][1]
    if index == 0 or index == len(pairs):
        return None
    x1, y1 = pairs[index - 1]
    x2, y2 = pairs[index]
    return y1 + (y2 - y1) * (target - x1) / (x2 - x1)


def linear_regression(x_values: list[float], y_values: list[float]) -> dict | None:
    if len(x_values) < 2 or len(x_values) != len(y_values):
        return None
    x_bar = statistics.fmean(x_values)
    y_bar = statistics.fmean(y_values)
    ss_xx = sum((x - x_bar) ** 2 for x in x_values)
    ss_yy = sum((y - y_bar) ** 2 for y in y_values)
    if ss_xx <= 0:
        return None
    ss_xy = sum((x - x_bar) * (y - y_bar) for x, y in zip(x_values, y_values))
    slope = ss_xy / ss_xx
    intercept = y_bar - slope * x_bar
    r2 = (ss_xy ** 2) / (ss_xx * ss_yy) if ss_yy > 0 else 0.0
    return {"intercept": intercept, "slope": slope, "r2": r2}


def calculate_metrics(final_rows: list[CleanedPoint], cfg: AppConfig) -> dict | None:
    """从最终平滑序列计算全部单曲线指标。"""
    if len(final_rows) < cfg.cleaning.minimum_numeric_points:
        return None
    densities = [p.density for p in final_rows]
    conductivities = [p.conductivity for p in final_rows]
    weights = [p.weight_g for p in final_rows]

    density_min, density_max = min(densities), max(densities)
    conductivity_min, conductivity_max = min(conductivities), max(conductivities)
    density_span = density_max - density_min
    conductivity_span = conductivity_max - conductivity_min
    if density_span <= 0 or conductivity_span <= 0:
        return None

    normalized = [(c - conductivity_min) / conductivity_span for c in conductivities]

    rho_abs = {
        threshold: interpolate_crossing(densities, normalized, threshold)
        for threshold in cfg.features.crossing_thresholds
    }
    rho_rel = {
        threshold: ((value - density_min) / density_span if value is not None else None)
        for threshold, value in rho_abs.items()
    }

    v_20_80 = None
    r20, r80 = rho_rel.get(0.20), rho_rel.get(0.80)
    if r20 is not None and r80 is not None:
        denominator = r80 - r20
        if denominator > 0:
            v_20_80 = 0.60 / denominator

    p_min, p_max = cfg.features.effective_pressure_mpa
    effective = [
        (p.density, p.conductivity)
        for p in final_rows
        if p_min <= cfg.geometry.pressure_mpa(p.weight_g) <= p_max
    ]
    effective_fit = (
        linear_regression([item[0] for item in effective], [item[1] for item in effective])
        if len(effective) >= cfg.features.minimum_effective_fit_points else None
    )

    tail_length = max(1, math.ceil(len(conductivities) * cfg.features.plateau_tail_fraction))
    tail = conductivities[-tail_length:]
    sigma_tail_mean = statistics.fmean(tail)
    sigma_tail_sd = statistics.stdev(tail) if len(tail) >= 2 else 0.0
    plateau_cv = 100.0 * sigma_tail_sd / sigma_tail_mean if sigma_tail_mean else None

    metrics = {
        "points_used": len(final_rows),
        "rho_min": density_min,
        "rho_max": density_max,
        "rho_span": density_span,
        "sigma_min": conductivity_min,
        "sigma_max": conductivity_max,
        "sigma_span": conductivity_span,
        "sigma_plateau": statistics.median(tail),
        "plateau_cv_percent": plateau_cv,
        "v_20_80": v_20_80,
        "k_eff": effective_fit["slope"] if effective_fit else None,
        "k_eff_r2": effective_fit["r2"] if effective_fit else None,
        "k_eff_points": len(effective),
    }
    for threshold, abs_value in rho_abs.items():
        key = f"{int(threshold * 100):02d}"
        metrics[f"rho_{key}_abs"] = abs_value
        metrics[f"rho_{key}_rel"] = rho_rel[threshold]
    # 历史字段名兼容（rho_20/rho_50/rho_80 = 相对位置）
    metrics["rho_20"] = rho_rel.get(0.20)
    metrics["rho_50"] = rho_rel.get(0.50)
    metrics["rho_80"] = rho_rel.get(0.80)
    metrics["sigma_at_density"] = {
        f"{target:.3f}": interpolate_at_density(densities, conductivities, target)
        for target in cfg.features.same_density_targets
    }
    return metrics
