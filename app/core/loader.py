"""原始 CSV / 清洗 CSV 加载器。

实际发现的格式变体（全部兼容）：
1. 原始 8 列 CSV：GBK，首行"参考质量"，表头[时间,电阻,重量,距离,密度,电导率,温度,湿度]
2. 清洗库 5 列：UTF-8-SIG，首行 can_kao_zhi_liang（拼音），表头[mi_du,dian_dao_lv,zhong_liang_g,dian_zu,ju_li]
3. 复测清洗库 3 列：UTF-8-SIG，无元数据行，表头[density,conductivity,weight_g]

格式探测规则：
- 首行若为 (参考质量|can_kao_zhi_liang|metadata, 数值) 视为元数据行
- 表头首列是 时间/timestamp -> raw；是 密度/density/mi_du -> cleaned

无法转数值的行、列数不足的行跳过并计数（invalid_numeric_rows / short_rows），不静默丢弃。
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

META_FIRST_CELL = {"参考质量", "can_kao_zhi_liang", "metadata_mass_g", "参考质量(g)", "mass_g"}
RAW_FIRST_CELL = {"时间", "timestamp", "time"}
CLEANED_FIRST_CELL = {"密度", "density", "mi_du"}

FILENAME_RE = re.compile(r"^(\d+)-(\d+)-(\d+)$")


@dataclass
class RawPoint:
    index: int                      # 数值行序号（从 0）
    timestamp: str = ""
    resistance_ohm: float = 0.0
    weight_g: float = 0.0
    distance_raw: float = 0.0
    density_raw: float | None = None
    conductivity_raw: float | None = None
    temperature_c: float | None = None
    humidity_rh: float | None = None


@dataclass
class LoadResult:
    metadata_mass_g: float | None
    points: list[RawPoint] = field(default_factory=list)
    invalid_numeric_rows: int = 0
    short_rows: int = 0
    encoding_used: str = ""
    source_path: str = ""
    kind: str = "raw"               # raw | cleaned
    filename_meta: dict = field(default_factory=dict)


def _try_float(value: str | None) -> float | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _read_rows(path: Path) -> tuple[list[list[str]], str]:
    """按 GBK -> UTF-8-SIG -> UTF-8 顺序尝试解码。"""
    last_error: Exception | None = None
    for enc in ("gbk", "utf-8-sig", "utf-8"):
        try:
            with path.open("r", encoding=enc, newline="") as handle:
                return list(csv.reader(handle)), enc
        except (UnicodeDecodeError, UnicodeError) as exc:
            last_error = exc
            continue
    raise ValueError(f"无法解码 CSV 文件 {path}: {last_error}")


def _parse_filename(path: Path) -> dict:
    stem = path.stem
    for suffix in ("_cleaned", "_recheck_cleaned", "_recheck"):
        stem = stem.replace(suffix, "")
    match = FILENAME_RE.match(stem)
    if not match:
        return {}
    iodine, mass_level, rep = map(int, match.groups())
    return {"iodine": iodine, "mass_level": mass_level, "rep": rep}


def load_csv(path: str | Path) -> LoadResult:
    path = Path(path)
    rows, encoding = _read_rows(path)
    if len(rows) < 2:
        raise ValueError(f"CSV 不完整（少于 2 行）: {path}")

    # 元数据行探测
    first = [cell.strip() for cell in rows[0]]
    has_meta_row = (
        len(first) >= 2
        and first[0].lower() in META_FIRST_CELL
        and _try_float(first[1]) is not None
    )
    if has_meta_row:
        metadata_mass = _try_float(first[1])
        header = [cell.strip() for cell in rows[1]]
        data_rows = rows[2:]
    else:
        metadata_mass = None
        header = [cell.strip() for cell in rows[0]]
        data_rows = rows[1:]

    header_key = header[0].lower() if header else ""
    if header_key in CLEANED_FIRST_CELL:
        kind = "cleaned"
    elif header_key in RAW_FIRST_CELL:
        kind = "raw"
    else:
        # 兜底：8 列且首列可读时间样式 -> raw；3 列数值 -> cleaned
        kind = "raw" if (data_rows and len(data_rows[0]) >= 8) else "cleaned"

    result = LoadResult(
        metadata_mass_g=metadata_mass,
        encoding_used=encoding,
        source_path=str(path),
        kind=kind,
        filename_meta=_parse_filename(path),
    )
    if kind == "cleaned":
        _parse_cleaned_rows(data_rows, result)
    else:
        _parse_raw_rows(data_rows, result)
    return result


def _parse_raw_rows(data_rows: list[list[str]], result: LoadResult) -> None:
    for row in data_rows:
        if len(row) < 8:
            if any(cell.strip() for cell in row):
                result.short_rows += 1
            continue
        values = [_try_float(cell) for cell in row[1:]]
        if any(v is None for v in values[:3]):    # 电阻/重量/距离必须可解析
            result.invalid_numeric_rows += 1
            continue
        result.points.append(RawPoint(
            index=len(result.points),
            timestamp=row[0].strip(),
            resistance_ohm=float(values[0]),
            weight_g=float(values[1]),
            distance_raw=float(values[2]),
            density_raw=values[3],
            conductivity_raw=values[4],
            temperature_c=values[5],
            humidity_rh=values[6],
        ))


def _parse_cleaned_rows(data_rows: list[list[str]], result: LoadResult) -> None:
    """清洗库 CSV -> (density, conductivity, weight_g)。派生值存于 point.extra。"""
    for row in data_rows:
        if len(row) < 3:
            if any(cell.strip() for cell in row):
                result.short_rows += 1
            continue
        density = _try_float(row[0])
        conductivity = _try_float(row[1])
        weight = _try_float(row[2])
        if density is None or conductivity is None or weight is None:
            result.invalid_numeric_rows += 1
            continue
        point = RawPoint(index=len(result.points), weight_g=weight)
        point.extra = {"density": density, "conductivity": conductivity}  # type: ignore[attr-defined]
        result.points.append(point)


def get_derived_cleaned_rows(result: LoadResult) -> list[tuple[float, float, float]]:
    """清洗库 CSV -> (density, conductivity, weight_g) 元组列表。"""
    return [
        (p.extra["density"], p.extra["conductivity"], p.weight_g)  # type: ignore[attr-defined]
        for p in result.points
    ]
