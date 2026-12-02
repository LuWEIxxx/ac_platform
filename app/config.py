"""算法配置加载：唯一参数来源为 active_carbon_methodology_config.json。

所有阈值、几何常数、预测器参数均从配置读取，代码不写死。
口径依据：analyze_recheck_800.py + analyze_cleaned_fingerprint.py（正式版本）。
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_FILENAME = "active_carbon_methodology_config.json"


def find_config_path(explicit: str | Path | None = None) -> Path:
    candidates = []
    if explicit is not None:
        candidates.append(Path(explicit))
    here = Path(__file__).resolve().parent
    candidates.extend([
        here.parent.parent / "config" / CONFIG_FILENAME,      # ac_platform/config/
        here.parent / "config" / CONFIG_FILENAME,
        here.parent.parent / CONFIG_FILENAME,                  # 兼容直接放根目录
    ])
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"找不到算法配置文件 {CONFIG_FILENAME}，搜索过: {[str(c) for c in candidates]}")


@dataclass(frozen=True)
class Geometry:
    distance_offset: float
    container_radius_internal: float
    electrode_radius_internal: float
    electrode_radius_m: float
    pi_legacy: float
    gravity_m_s2: float

    def recalc_density(self, effective_mass_g: float, distance_raw: float) -> float:
        thickness_cm = (distance_raw - self.distance_offset) / 10.0
        if thickness_cm <= 0:
            return 0.0
        return effective_mass_g / (thickness_cm * self.container_radius_internal ** 2 * self.pi_legacy) * 1000.0

    def recalc_conductivity(self, distance_raw: float, resistance_ohm: float) -> float:
        thickness_cm = (distance_raw - self.distance_offset) / 10.0
        if thickness_cm <= 0 or resistance_ohm <= 0:
            return 0.0
        return (thickness_cm / 10.0) / (resistance_ohm * self.electrode_radius_internal ** 2 * self.pi_legacy)

    def pressure_mpa(self, weight_g: float) -> float:
        area_m2 = math.pi * self.electrode_radius_m ** 2
        return (weight_g / 1000.0) * self.gravity_m_s2 / area_m2 / 1_000_000.0


@dataclass(frozen=True)
class CleaningConfig:
    minimum_numeric_points: int
    max_index_early_fraction: float
    max_index_late_fraction: float
    fallback_max_weight_fraction: float
    fallback_second_half_only: bool
    unloading_drop_g: float
    unloading_arm_g: float
    weight_max_g: float
    isolated_resistance_spike_ohm: float
    moving_average_window: int
    residual_sigma_limit: float


@dataclass(frozen=True)
class FeatureConfig:
    plateau_tail_fraction: float
    crossing_thresholds: tuple
    effective_pressure_mpa: tuple
    minimum_effective_fit_points: int
    same_density_targets: tuple


@dataclass(frozen=True)
class MassCorrectionConfig:
    reference_mass_g: float
    minimum_distinct_mass_points_to_fit: int
    select_power_if_r2_advantage_gt: float


@dataclass(frozen=True)
class PredictionConfig:
    model_version: str
    material_domain: str
    effective_mass_range_g: tuple
    minimum_valid_replicates: int
    input_domain: tuple
    intercept: float
    coefficient_rho_50: float
    display_rounding_step: int
    output_domain: tuple
    model_r2: float
    loocv_rmse: float
    default_disclaimer_zh: str


@dataclass(frozen=True)
class AuditConfig:
    curve_range_outlier_min_group_size: int
    recommended_plateau_cv_warning_percent: float


@dataclass(frozen=True)
class AppConfig:
    raw: dict
    versions: dict
    geometry: Geometry
    cleaning: CleaningConfig
    features: FeatureConfig
    mass_correction: MassCorrectionConfig
    prediction: PredictionConfig
    audit: AuditConfig
    acquisition: dict = field(default_factory=dict)
    known_mass_overrides: tuple = tuple()

    @property
    def algorithm_version(self) -> str:
        return self.features_version + "+" + self.cleaning_version

    @property
    def cleaning_version(self) -> str:
        return self.versions.get("cleaning", "unknown")

    @property
    def features_version(self) -> str:
        return self.versions.get("features", "unknown")

    @property
    def calibration_version(self) -> str:
        return self.versions.get("calibration", "unknown")


def load_config(explicit_path: str | Path | None = None) -> AppConfig:
    path = find_config_path(explicit_path)
    raw = json.loads(path.read_text(encoding="utf-8"))

    geo = raw["geometry"]
    cln = raw["cleaning"]
    feat = raw["features"]
    mc = raw["mass_correction"]
    prd = raw["prediction"]
    aud = raw["audit"]
    est = prd["provisional_estimator"]

    return AppConfig(
        raw=raw,
        versions=raw.get("versions", {}),
        geometry=Geometry(
            distance_offset=float(geo["distance_offset"]),
            container_radius_internal=float(geo["container_radius_internal"]),
            electrode_radius_internal=float(geo["electrode_radius_internal"]),
            electrode_radius_m=float(geo["electrode_radius_m"]),
            pi_legacy=float(geo["pi_legacy"]),
            gravity_m_s2=float(geo["gravity_m_s2"]),
        ),
        cleaning=CleaningConfig(
            minimum_numeric_points=int(cln["minimum_numeric_points"]),
            max_index_early_fraction=float(cln["max_weight_index_normal_fraction"][0]),
            max_index_late_fraction=float(cln["max_weight_index_normal_fraction"][1]),
            fallback_max_weight_fraction=float(cln["fallback_max_weight_fraction"]),
            fallback_second_half_only=bool(cln.get("fallback_search_second_half_only", True)),
            unloading_drop_g=float(cln["unloading_drop_g"]),
            unloading_arm_g=float(cln["unloading_arm_g"]),
            weight_max_g=float(cln["weight_max_g"]),
            isolated_resistance_spike_ohm=float(cln["isolated_resistance_spike_ohm"]),
            moving_average_window=int(cln["moving_average_window"]),
            residual_sigma_limit=float(cln["residual_sigma_limit"]),
        ),
        features=FeatureConfig(
            plateau_tail_fraction=float(feat["plateau_tail_fraction"]),
            crossing_thresholds=tuple(float(t) for t in feat["crossing_thresholds"]),
            effective_pressure_mpa=(
                float(feat["effective_pressure_mpa"][0]),
                float(feat["effective_pressure_mpa"][1]),
            ),
            minimum_effective_fit_points=int(feat["minimum_effective_fit_points"]),
            same_density_targets=tuple(float(t) for t in feat["same_density_targets"]),
        ),
        mass_correction=MassCorrectionConfig(
            reference_mass_g=float(mc["reference_mass_g"]),
            minimum_distinct_mass_points_to_fit=int(mc["minimum_distinct_mass_points_to_fit"]),
            select_power_if_r2_advantage_gt=float(mc["select_power_if_r2_advantage_gt"]),
        ),
        prediction=PredictionConfig(
            model_version=str(est["model_version"]),
            material_domain=str(est["material_domain"]),
            effective_mass_range_g=(
                float(est["effective_mass_range_g"][0]),
                float(est["effective_mass_range_g"][1]),
            ),
            minimum_valid_replicates=int(est["minimum_valid_replicates"]),
            input_domain=(float(est["input_domain"][0]), float(est["input_domain"][1])),
            intercept=float(est["intercept"]),
            coefficient_rho_50=float(est["coefficient_rho_50"]),
            display_rounding_step=int(est["display_rounding_step"]),
            output_domain=(float(est["output_domain"][0]), float(est["output_domain"][1])),
            model_r2=float(est["model_r2"]),
            loocv_rmse=float(est["loocv_rmse"]),
            default_disclaimer_zh=str(prd.get("default_disclaimer_zh", "")),
        ),
        audit=AuditConfig(
            curve_range_outlier_min_group_size=int(aud["curve_range_outlier_min_group_size"]),
            recommended_plateau_cv_warning_percent=float(aud["recommended_plateau_cv_warning_percent"]),
        ),
        acquisition=raw.get("acquisition", {}),
        known_mass_overrides=tuple(
            {"scope": item["scope"], "effective_mass_g": float(item["effective_mass_g"]), "reason": item["reason"]}
            for item in raw.get("known_mass_overrides", [])
        ),
    )
