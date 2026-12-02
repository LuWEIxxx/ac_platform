"""分析流水线门面：原始 CSV / 清洗库 CSV / 内存点列表 -> 完整分析结果。

对应方法学文档第 14 节 AnalyzeRunResponse 结构。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app.config import AppConfig, load_config
from app.core import loader as loader_mod
from app.core.audit import gate_run
from app.core.cleaning import run_cleaning
from app.core.features import calculate_metrics
from app.core.provenance import build_provenance


@dataclass
class RunAnalysis:
    run_id: str
    source_file: str = ""
    metadata_mass_g: float | None = None
    effective_mass_g: float | None = None
    status: str = "invalid"                    # valid | warning | invalid
    prediction_allowed: bool = False
    error_code: str | None = None
    counts: dict = field(default_factory=dict)
    metrics: dict | None = None
    audit: list = field(default_factory=list)
    curves: dict = field(default_factory=dict)
    provenance: dict = field(default_factory=dict)
    load_info: dict = field(default_factory=dict)


def analyze_csv(csv_path: str | Path, cfg: AppConfig | None = None,
                effective_mass_override: float | None = None,
                run_id: str = "", mass_override_reason: str | None = None,
                precomputed_is_final: bool = False) -> RunAnalysis:
    """分析单个 CSV 文件（原始 8 列或清洗库格式自动识别）。

    precomputed_is_final: cleaned 输入已是最终平滑序列时为 True（如 recheck 派生产物），
    跳过二次清洗直接计算指标。
    """
    cfg = cfg or load_config()
    csv_path = Path(csv_path)
    load = loader_mod.load_csv(csv_path)

    effective_mass = effective_mass_override if effective_mass_override is not None else load.metadata_mass_g

    analysis = RunAnalysis(
        run_id=run_id or csv_path.stem,
        source_file=str(csv_path),
        metadata_mass_g=load.metadata_mass_g,
        effective_mass_g=effective_mass,
        load_info={
            "encoding_used": load.encoding_used,
            "kind": load.kind,
            "invalid_numeric_rows": load.invalid_numeric_rows,
            "short_rows": load.short_rows,
        },
        provenance=build_provenance(csv_path, cfg),
    )
    if mass_override_reason:
        analysis.load_info["mass_override_reason"] = mass_override_reason

    precomputed = None
    if load.kind == "cleaned":
        precomputed = loader_mod.get_derived_cleaned_rows(load)

    cleaning = run_cleaning(load, effective_mass, cfg, precomputed_rows=precomputed,
                            precomputed_is_final=precomputed_is_final)
    analysis.counts = {
        "raw_points": cleaning.counts.raw_points,
        "numeric_points": cleaning.counts.numeric_points,
        "forward_points": cleaning.counts.forward_points,
        "removed_unloading": cleaning.counts.removed_unloading,
        "removed_overweight": cleaning.counts.removed_overweight,
        "removed_resistance_spikes": cleaning.counts.removed_resistance_spikes,
        "removed_nonpositive": cleaning.counts.removed_nonpositive,
        "removed_residual_3sigma": cleaning.counts.removed_residual_3sigma,
        "points_used": cleaning.counts.points_used,
    }

    if not cleaning.ok:
        analysis.error_code = cleaning.error_code
        gating = gate_run(None, cleaning.error_code, effective_mass, cfg)
        analysis.status = gating.status
        analysis.prediction_allowed = gating.prediction_allowed
        analysis.audit = [{"severity": i.severity, "code": i.code, "message": i.message} for i in gating.items]
        return analysis

    metrics = calculate_metrics(cleaning.final_rows, cfg)
    if metrics is not None:
        metrics["outliers_removed"] = cleaning.counts.removed_residual_3sigma
    if metrics is None:
        analysis.error_code = "nonpositive_span"
        gating = gate_run(None, "nonpositive_span", effective_mass, cfg)
        analysis.status = gating.status
        analysis.prediction_allowed = gating.prediction_allowed
        analysis.audit = [{"severity": i.severity, "code": i.code, "message": i.message} for i in gating.items]
        return analysis

    removed_ratio = None
    positive_points = cleaning.counts.points_used + cleaning.counts.removed_residual_3sigma
    if positive_points > 0:
        removed_ratio = cleaning.counts.removed_residual_3sigma / positive_points

    gating = gate_run(metrics, None, effective_mass, cfg, removed_ratio=removed_ratio)
    analysis.metrics = metrics
    analysis.status = gating.status
    analysis.prediction_allowed = gating.prediction_allowed and metrics.get("rho_50") is not None
    analysis.audit = [{"severity": i.severity, "code": i.code, "message": i.message} for i in gating.items]

    analysis.curves = {
        "cleaned": [
            {"density": p.density, "conductivity": p.conductivity, "weight_g": p.weight_g}
            for p in cleaning.final_rows
        ],
        "normalized": [
            {"rho_relative": r, "sigma_normalized": s}
            for r, s in cleaning.normalized
        ],
        "rejected": [
            {"source_index": r.source_index, "reason_code": r.reason_code}
            for r in cleaning.rejected
        ],
    }
    return analysis


def analyze_points(points: list[dict], effective_mass_g: float, cfg: AppConfig | None = None,
                   run_id: str = "") -> RunAnalysis:
    """分析内存中的采集点（AcquisitionPoint 列表），用于采完即析。"""
    cfg = cfg or load_config()
    from app.core.loader import LoadResult, RawPoint

    load = LoadResult(metadata_mass_g=effective_mass_g)
    for item in points:
        load.points.append(RawPoint(
            index=len(load.points),
            timestamp=item.get("timestamp", ""),
            resistance_ohm=float(item.get("resistance_ohm", 0)),
            weight_g=float(item.get("weight_g", 0)),
            distance_raw=float(item.get("distance_raw", 0)),
            temperature_c=item.get("temperature_c"),
            humidity_rh=item.get("humidity_rh"),
        ))

    analysis = RunAnalysis(
        run_id=run_id or "live",
        metadata_mass_g=effective_mass_g,
        effective_mass_g=effective_mass_g,
        provenance=build_provenance(None, cfg),
        load_info={"kind": "live"},
    )

    cleaning = run_cleaning(load, effective_mass_g, cfg)
    analysis.counts = {
        "raw_points": cleaning.counts.raw_points,
        "numeric_points": cleaning.counts.numeric_points,
        "forward_points": cleaning.counts.forward_points,
        "removed_unloading": cleaning.counts.removed_unloading,
        "removed_overweight": cleaning.counts.removed_overweight,
        "removed_resistance_spikes": cleaning.counts.removed_resistance_spikes,
        "removed_nonpositive": cleaning.counts.removed_nonpositive,
        "removed_residual_3sigma": cleaning.counts.removed_residual_3sigma,
        "points_used": cleaning.counts.points_used,
    }
    if not cleaning.ok:
        analysis.error_code = cleaning.error_code
        gating = gate_run(None, cleaning.error_code, effective_mass_g, cfg)
        analysis.status, analysis.prediction_allowed = gating.status, gating.prediction_allowed
        analysis.audit = [{"severity": i.severity, "code": i.code, "message": i.message} for i in gating.items]
        return analysis

    metrics = calculate_metrics(cleaning.final_rows, cfg)
    if metrics is not None:
        metrics["outliers_removed"] = cleaning.counts.removed_residual_3sigma
    if metrics is None:
        analysis.error_code = "nonpositive_span"
        analysis.status = "invalid"
        analysis.prediction_allowed = False
        return analysis

    positive_points = cleaning.counts.points_used + cleaning.counts.removed_residual_3sigma
    removed_ratio = cleaning.counts.removed_residual_3sigma / positive_points if positive_points else None
    gating = gate_run(metrics, None, effective_mass_g, cfg, removed_ratio=removed_ratio)
    analysis.metrics = metrics
    analysis.status = gating.status
    analysis.prediction_allowed = gating.prediction_allowed and metrics.get("rho_50") is not None
    analysis.audit = [{"severity": i.severity, "code": i.code, "message": i.message} for i in gating.items]
    analysis.curves = {
        "cleaned": [
            {"density": p.density, "conductivity": p.conductivity, "weight_g": p.weight_g}
            for p in cleaning.final_rows
        ],
        "normalized": [
            {"rho_relative": r, "sigma_normalized": s} for r, s in cleaning.normalized
        ],
        "rejected": [
            {"source_index": r.source_index, "reason_code": r.reason_code} for r in cleaning.rejected
        ],
    }
    return analysis
