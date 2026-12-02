"""阶段性碘值估算器：provisional-rho50-ols-v1。

必须标记为 research_screening / confidence=low，不显示为标准检测值。
强制适用条件（方法学 13.4.5）：柱状碳、中质量方案、≥3 有效重复、
rho_50_group_mean 在标定输入域内。超域返回 out_of_domain，不外推。
"""
from __future__ import annotations

import math
import statistics

from app.config import AppConfig


def predict_iodine(run_records: list[dict], cfg: AppConfig,
                   material_domain: str = "columnar_carbon",
                   particle_size_mm: float | None = None) -> dict:
    """对一组重复曲线输出阶段性碘值估算。

    run_records: 每条曲线的指标 dict（含 status/rho_50/effective_mass_g/warnings）。
    """
    est = cfg.prediction
    response = {
        "status": None,
        "result_type": "research_screening",
        "method": est.model_version,
        "confidence": "low" if est.model_version.startswith("provisional") else None,
        "model_version": est.model_version,
        "model_r2": est.model_r2,
        "loocv_rmse": est.loocv_rmse,
        "warnings": [],
        "iodine_estimate": None,
        "iodine_raw": None,
        "interval_95": None,
        "screening_band": None,
        "n_valid_replicates": None,
        "rho_50_group_mean": None,
        "rho_50_group_sd": None,
        "disclaimer": est.default_disclaimer_zh,
    }

    def reject(status: str, message: str) -> dict:
        response["status"] = status
        response["warnings"].append(message)
        return response

    # 适用域检查：材料域
    if material_domain != est.material_domain:
        return reject("out_of_domain", f"材料域 {material_domain} 不在标定域（{est.material_domain}），仅展示导电响应指纹")

    # 有效重复筛选
    valid = [r for r in run_records if r.get("prediction_allowed", True)]
    invalid = [r for r in run_records if not r.get("prediction_allowed", True)]
    rho_values = [r["rho_50"] for r in valid if r.get("rho_50") is not None]

    if invalid:
        response["warnings"].append(f"{len(invalid)} 条曲线质量门控为 invalid，已从汇总中剔除")

    # warning 曲线保留但警告传递到结果
    warned = [r for r in valid if r.get("status") == "warning"]
    if warned:
        response["warnings"].append(f"{len(warned)} 条曲线带 warning，结果需人工复核")

    n_valid = len(rho_values)
    response["n_valid_replicates"] = n_valid

    if n_valid < est.minimum_valid_replicates:
        return reject("quality_rejected",
                      f"有效重复仅 {n_valid} 条（要求 ≥{est.minimum_valid_replicates}），只允许显示单曲线预览")

    # 质量范围检查（中质量方案）
    masses = [r.get("effective_mass_g") for r in valid if r.get("rho_50") is not None]
    if masses:
        m_lo, m_hi = est.effective_mass_range_g
        out_mass = [m for m in masses if not (m_lo <= m <= m_hi)]
        if out_mass:
            return reject("out_of_domain",
                          f"有效质量 {out_mass} 超出中质量标定范围 [{m_lo}, {m_hi}] g")

    group_mean = statistics.fmean(rho_values)
    group_sd = statistics.stdev(rho_values) if n_valid >= 2 else 0.0
    response["rho_50_group_mean"] = group_mean
    response["rho_50_group_sd"] = group_sd

    d_lo, d_hi = est.input_domain
    if not (d_lo <= group_mean <= d_hi):
        return reject("out_of_domain",
                      f"rho_50 组均值 {group_mean:.6f} 超出标定输入域 [{d_lo:.6f}, {d_hi:.6f}]，禁止外推")

    iodine_raw = est.intercept + est.coefficient_rho_50 * group_mean
    response["iodine_raw"] = iodine_raw

    step = est.display_rounding_step
    iodine_estimate = round(iodine_raw / step) * step
    o_lo, o_hi = est.output_domain
    iodine_estimate = min(o_hi, max(o_lo, iodine_estimate))
    response["iodine_estimate"] = iodine_estimate

    # 不确定度：测量标准误传播 + 模型 RMSE
    u_measure = abs(est.coefficient_rho_50) * group_sd / math.sqrt(n_valid)
    u_total = math.sqrt(est.loocv_rmse ** 2 + u_measure ** 2)
    response["interval_95"] = [
        max(o_lo, iodine_raw - 1.96 * u_total),
        min(o_hi, iodine_raw + 1.96 * u_total),
    ]
    response["screening_band"] = [
        max(o_lo, iodine_raw - 200.0),
        min(o_hi, iodine_raw + 200.0),
    ]
    response["status"] = "predicted"
    response["warnings"].append("阶段性低置信度估计，不替代标准碘值检测")
    return response
