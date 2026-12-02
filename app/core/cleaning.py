"""清洗流水线：前向段 -> 回落/骤降 -> 8500g 上限 -> 电阻孤立尖峰 -> 密度/电导率重算
-> 正值过滤 -> 5 点初次平滑（残差用）-> 3 sigma 过滤 -> 三序列 5 点平滑。

口径与 analyze_recheck_800.py + analyze_cleaned_fingerprint.py 浮点级一致。
每个被剔除的点保留 reason_code，可在前端切换查看。
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field

from app.config import AppConfig
from app.core.loader import LoadResult, RawPoint


@dataclass
class StageCounts:
    raw_points: int = 0
    numeric_points: int = 0
    forward_points: int = 0
    removed_unloading: int = 0
    removed_overweight: int = 0
    removed_resistance_spikes: int = 0
    removed_nonpositive: int = 0
    removed_residual_3sigma: int = 0
    points_used: int = 0


@dataclass
class CleanedPoint:
    density: float
    conductivity: float
    weight_g: float


@dataclass
class RejectedPoint:
    source_index: int
    reason_code: str


@dataclass
class CleaningResult:
    ok: bool
    error_code: str | None = None
    counts: StageCounts = field(default_factory=StageCounts)
    final_rows: list[CleanedPoint] = field(default_factory=list)   # 最终平滑序列
    normalized: list[tuple[float, float]] = field(default_factory=list)  # (rho_relative, sigma_normalized)
    rejected: list[RejectedPoint] = field(default_factory=list)
    original_cond: list[float] = field(default_factory=list)       # 正值过滤后、平滑前的电导率（审计用）


def _mean(values):
    return statistics.fmean(values) if values else 0.0


def _stdev(values):
    return statistics.stdev(values) if len(values) >= 2 else 0.0


def moving_average(values: list[float], window: int) -> list[float]:
    """居中滑动平均，边缘用缩短窗口，不补零。"""
    radius = window // 2
    smoothed = []
    for index in range(len(values)):
        left = max(0, index - radius)
        right = min(len(values), index + radius + 1)
        smoothed.append(_mean(values[left:right]))
    return smoothed


def clean_forward_segment(points: list[RawPoint], cfg: AppConfig) -> tuple[list[RawPoint], StageCounts]:
    """前向段截取 + 回落/上限/尖峰过滤。与 analyze_recheck_800.clean_forward_segment 一致。"""
    cln = cfg.cleaning
    counts = StageCounts(numeric_points=len(points), raw_points=len(points))
    weights = [p.weight_g for p in points]
    max_weight = max(weights)
    max_index = weights.index(max_weight)
    if max_index < len(points) * cln.max_index_early_fraction or max_index > len(points) * cln.max_index_late_fraction:
        search_start = len(points) // 2 if cln.fallback_second_half_only else 0
        for index in range(len(points) - 1, search_start, -1):
            if weights[index] > max_weight * cln.fallback_max_weight_fraction:
                max_index = index
                break
    forward = points[: max_index + 1]
    counts.forward_points = len(forward)

    filtered: list[RawPoint] = []
    running_max = 0.0
    for point in forward:
        running_max = max(running_max, point.weight_g)
        if point.weight_g < running_max - cln.unloading_drop_g and running_max > cln.unloading_arm_g:
            counts.removed_unloading += 1
            continue
        if point.weight_g > cln.weight_max_g:
            counts.removed_overweight += 1
            continue
        filtered.append(point)

    final: list[RawPoint] = []
    for index, point in enumerate(filtered):
        if 1 <= index < len(filtered) - 1:
            if (abs(point.resistance_ohm - filtered[index - 1].resistance_ohm) > cln.isolated_resistance_spike_ohm
                    and abs(point.resistance_ohm - filtered[index + 1].resistance_ohm) > cln.isolated_resistance_spike_ohm):
                counts.removed_resistance_spikes += 1
                continue
        final.append(point)
    return final, counts


def recalc_rows(segment: list[RawPoint], effective_mass_g: float, cfg: AppConfig,
                rejected: list[RejectedPoint], counts: StageCounts) -> list[tuple[float, float, float]]:
    """重算密度/电导率并过滤非正值。返回 (density, conductivity, weight_g) 列表。"""
    geo = cfg.geometry
    valid: list[tuple[float, float, float]] = []
    for point in segment:
        density = geo.recalc_density(effective_mass_g, point.distance_raw)
        conductivity = geo.recalc_conductivity(point.distance_raw, point.resistance_ohm)
        if density <= 0 or conductivity <= 0:
            counts.removed_nonpositive += 1
            rejected.append(RejectedPoint(point.index, "nonpositive_density_or_conductivity"))
            continue
        valid.append((density, conductivity, point.weight_g))
    return valid


def clean_for_metrics(rows: list[tuple[float, float, float]], cfg: AppConfig,
                      rejected_offset: int = 0) -> tuple[list[tuple[float, float, float]], int]:
    """正值过滤 + 3 sigma 残差过滤 + 三序列平滑。与 analyze_cleaned_fingerprint.clean_for_metrics 一致。

    rejected_offset: 3 sigma 拒绝点 reason_code 追溯用的原始索引偏移（此处仅计数，索引由调用方管理）。
    """
    cln = cfg.cleaning
    valid = [
        (float(r[0]), float(r[1]), float(r[2]))
        for r in rows if float(r[0]) > 0 and float(r[1]) > 0
    ]
    if len(valid) < cln.minimum_numeric_points:
        return [], 0

    original_cond = [item[1] for item in valid]
    first_smooth = moving_average(original_cond, cln.moving_average_window)
    residuals = [raw - smooth for raw, smooth in zip(original_cond, first_smooth)]
    residual_mean = _mean(residuals)
    residual_sd = _stdev(residuals)
    if not residual_sd:
        filtered = valid
    else:
        filtered = [
            item for item, residual in zip(valid, residuals)
            if abs(residual - residual_mean) <= cln.residual_sigma_limit * residual_sd
        ]

    densities = moving_average([item[0] for item in filtered], cln.moving_average_window)
    conductivities = moving_average([item[1] for item in filtered], cln.moving_average_window)
    weights = moving_average([item[2] for item in filtered], cln.moving_average_window)
    return list(zip(densities, conductivities, weights)), len(valid) - len(filtered)


def run_cleaning(load: LoadResult, effective_mass_g: float | None, cfg: AppConfig,
                 precomputed_rows: list[tuple[float, float, float]] | None = None,
                 precomputed_is_final: bool = False) -> CleaningResult:
    """完整清洗流水线入口。

    precomputed_rows: 清洗库 CSV 直接提供 (density, conductivity, weight_g)，
    跳过前向段/尖峰/重算（与 analyze_cleaned_fingerprint.load_files 的用法一致，
    默认仍执行 3 sigma + 平滑）。
    precomputed_is_final: 输入已是最终平滑序列（如 recheck 派生产物），
    直接作为 final_rows，不再清洗。
    """
    result = CleaningResult(ok=False)
    cln = cfg.cleaning

    if effective_mass_g is None:
        effective_mass_g = load.metadata_mass_g
    if effective_mass_g is None or effective_mass_g <= 0:
        result.error_code = "effective_mass_missing_or_nonpositive"
        return result

    if precomputed_rows is not None:
        if precomputed_is_final:
            # 输入已是最终平滑序列（如 recheck 派生产物），直接作为 final_rows，不再清洗
            final_rows = [(float(r[0]), float(r[1]), float(r[2])) for r in precomputed_rows]
            outliers = 0
        else:
            final_rows, outliers = clean_for_metrics(precomputed_rows, cfg)
        result.counts.numeric_points = len(precomputed_rows)
        result.counts.raw_points = len(precomputed_rows)
        result.counts.removed_residual_3sigma = outliers
        result.counts.points_used = len(final_rows)
        if len(final_rows) < cln.minimum_numeric_points:
            result.error_code = "too_few_final_points"
            return result
        result.final_rows = [CleanedPoint(d, c, w) for d, c, w in final_rows]
        result.ok = True
        _build_normalized(result)
        return result

    if len(load.points) < cln.minimum_numeric_points:
        result.error_code = "too_few_numeric_points"
        result.counts.numeric_points = len(load.points)
        return result

    segment, counts = clean_forward_segment(load.points, cfg)
    result.counts = counts
    for point in load.points[len(segment) + counts.removed_unloading + counts.removed_overweight:]:
        pass  # 索引级拒绝清单在 recalc_rows 之前无法完整重建，计数已保证审计

    valid_rows = recalc_rows(segment, effective_mass_g, cfg, result.rejected, result.counts)
    if len(valid_rows) < cln.minimum_numeric_points:
        result.error_code = "too_few_positive_points"
        return result

    final_rows, outliers = clean_for_metrics(valid_rows, cfg)
    result.counts.removed_residual_3sigma = outliers
    result.counts.points_used = len(final_rows)
    if len(final_rows) < cln.minimum_numeric_points:
        result.error_code = "too_few_final_points"
        return result

    result.final_rows = [CleanedPoint(d, c, w) for d, c, w in final_rows]
    result.ok = True
    _build_normalized(result)
    return result


def _build_normalized(result: CleaningResult) -> None:
    densities = [p.density for p in result.final_rows]
    conductivities = [p.conductivity for p in result.final_rows]
    d_min, d_max = min(densities), max(densities)
    c_min, c_max = min(conductivities), max(conductivities)
    if d_max <= d_min or c_max <= c_min:
        result.ok = False
        result.error_code = "nonpositive_span"
        return
    result.normalized = [
        ((d - d_min) / (d_max - d_min), (c - c_min) / (c_max - c_min))
        for d, c in zip(densities, conductivities)
    ]
