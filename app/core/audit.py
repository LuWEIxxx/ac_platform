"""曲线级质量审计与三档门控：valid / warning / invalid。

依据方法学文档第 12 节。审计只标记不自动删除。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.config import AppConfig


@dataclass
class AuditItem:
    severity: str          # info | warning | error
    code: str
    message: str


@dataclass
class GatingResult:
    status: str            # valid | warning | invalid
    prediction_allowed: bool
    items: list[AuditItem] = field(default_factory=list)

    def add(self, severity: str, code: str, message: str) -> None:
        self.items.append(AuditItem(severity, code, message))


def gate_run(metrics: dict | None, cleaning_error: str | None,
             effective_mass_g: float | None, cfg: AppConfig,
             removed_ratio: float | None = None) -> GatingResult:
    result = GatingResult(status="valid", prediction_allowed=True)

    if cleaning_error is not None or metrics is None:
        result.status = "invalid"
        result.prediction_allowed = False
        code = cleaning_error or "uncalculable"
        messages = {
            "too_few_numeric_points": "数值点少于 20，曲线不可计算",
            "too_few_positive_points": "正值有效点少于 20，曲线不可计算",
            "too_few_final_points": "3 sigma 过滤后少于 20 点，曲线不可计算",
            "nonpositive_span": "密度或电导率跨度非正，疑似传感器/计算异常",
            "effective_mass_missing_or_nonpositive": "有效装样质量缺失或非正，需修正元数据",
        }
        result.add("error", code, messages.get(code, code))
        return result

    if effective_mass_g is None or effective_mass_g <= 0:
        result.status = "invalid"
        result.prediction_allowed = False
        result.add("error", "effective_mass_missing_or_nonpositive", "有效装样质量缺失或非正")
        return result

    # warning 级
    if metrics.get("rho_50") is None:
        # rho_50 缺失：可显示曲线，但不可预测
        result.add("warning", "rho_50_no_upward_crossing", "归一化电导率无 50% 首次向上穿越点")
    if metrics.get("rho_80") is None or metrics.get("rho_20") is None:
        result.add("warning", "rho_20_or_80_missing", "rho_20 或 rho_80 缺失，v_20_80 为空")
    if metrics.get("k_eff") is None:
        result.add("warning", "k_eff_insufficient_points", "有效压力区间拟合点少于 10，k_eff 为空")
    if removed_ratio is not None and removed_ratio > 0.05:
        result.add("warning", "high_removal_ratio",
                   f"3 sigma 剔除比例 {removed_ratio:.1%} 偏高，建议复核原始曲线")
    cv = metrics.get("plateau_cv_percent")
    if cv is not None and cv >= cfg.audit.recommended_plateau_cv_warning_percent:
        result.add("warning", "plateau_cv_high",
                   f"平台 CV = {cv:.1f}% ≥ {cfg.audit.recommended_plateau_cv_warning_percent}%，建议重复实验")
    v = metrics.get("v_20_80")
    if v is not None and v > 50:
        result.add("warning", "high_v_20_80",
                   f"v_20_80 = {v:.2f} 为高值，需结合归一化曲线复核导电跃迁")

    if result.items:
        result.status = "warning"
    return result


def audit_group(records: list[dict], cfg: AppConfig) -> list[dict]:
    """组级审计：mass_ref_mismatch / curve_range_outlier / insufficient_mass_levels。

    与 analyze_cleaned_fingerprint.build_audit 口径一致。
    """
    import statistics
    audit: list[dict] = []
    by_group: dict[tuple, list[dict]] = {}
    for record in records:
        key = (record.get("iodine"), record.get("mass_level"))
        by_group.setdefault(key, []).append(record)

    for (iodine, mass_level), group_records in sorted(by_group.items(), key=lambda kv: (kv[0][0] or 0, kv[0][1] or 0)):
        masses = sorted({record["mass_ref_g"] for record in group_records if record.get("mass_ref_g") is not None})
        if len(masses) > 1:
            audit.append({
                "type": "mass_ref_mismatch",
                "iodine": iodine,
                "mass_level": mass_level,
                "details": f"同一命名层级存在多个参考质量: {masses}",
            })
        if len(group_records) >= cfg.audit.curve_range_outlier_min_group_size:
            spans = [record["rho_span"] for record in group_records if record.get("rho_span") is not None]
            if spans:
                median_span = statistics.median(spans)
                span_mad = statistics.median(abs(v - median_span) for v in spans)
                span_limit = max(median_span * 3.0, median_span + 4.0 * span_mad)
                for record in group_records:
                    if record.get("rho_span") is not None and record["rho_span"] > span_limit:
                        audit.append({
                            "type": "curve_range_outlier",
                            "iodine": iodine,
                            "mass_level": mass_level,
                            "details": f"{record['file']} 的 rho_span={record['rho_span']:.4f}，组中位数为 {median_span:.4f}。",
                        })

    by_iodine: dict = {}
    for record in records:
        by_iodine.setdefault(record.get("iodine"), []).append(record)
    for iodine, iodine_records in sorted(by_iodine.items(), key=lambda kv: kv[0] or 0):
        levels = sorted({record.get("mass_level") for record in iodine_records if record.get("mass_level") is not None})
        if len(levels) < 3:
            audit.append({
                "type": "insufficient_mass_levels",
                "iodine": iodine,
                "mass_level": None,
                "details": f"仅有质量层级 {levels}，质量校正模型无法验证。",
            })
    return audit
