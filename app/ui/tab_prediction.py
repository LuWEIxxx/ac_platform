"""预测页：选择重复组 -> 阶段性碘值估算（research_screening）+ 适用域说明 + 研究性声明。"""
from __future__ import annotations

import json
from pathlib import Path

from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
                             QGroupBox, QFormLayout, QComboBox, QMessageBox, QTextEdit,
                             QDoubleSpinBox, QCheckBox)
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont, QColor

from app.core.prediction import predict_iodine


class PredictionTab(QWidget):
    def __init__(self, state, main_window):
        super().__init__()
        self.state = state
        self.mw = main_window
        self._init_ui()

    def _init_ui(self):
        root = QVBoxLayout(self)
        # 适用条件表单
        g_cfg = QGroupBox("预测适用条件")
        f = QFormLayout(g_cfg)
        self.material_domain = QComboBox(); self.material_domain.addItems(["柱状碳", "椰壳碳"])
        self.material_domain.setCurrentText("柱状碳")
        self.particle_size = QDoubleSpinBox(); self.particle_size.setRange(0,20); self.particle_size.setValue(2.0)
        self.mass_lo = QDoubleSpinBox(); self.mass_lo.setRange(0,200); self.mass_lo.setValue(24.4); self.mass_lo.setDecimals(2)
        self.mass_hi = QDoubleSpinBox(); self.mass_hi.setRange(0,200); self.mass_hi.setValue(27.6); self.mass_hi.setDecimals(2)
        self.min_rep = self.state.cfg.prediction.minimum_valid_replicates
        f.addRow("活性炭类型", self.material_domain)
        f.addRow("粒径(mm)", self.particle_size)
        f.addRow("有效质量范围(g)", _row(self.mass_lo, self.mass_hi))
        f.addRow("最少有效重复", QLabel(str(self.min_rep)))
        root.addWidget(g_cfg)

        # 数据来源选择
        g_sel = QGroupBox("重复组选择")
        s = QVBoxLayout(g_sel)
        h = QHBoxLayout()
        h.addWidget(QLabel("碘值组："))
        self.iodine_combo = QComboBox()
        self.refresh_btn = QPushButton("刷新（来自组汇总页）")
        self.refresh_btn.clicked.connect(self.refresh_groups)
        h.addWidget(self.iodine_combo, 1); h.addWidget(self.refresh_btn)
        s.addLayout(h)
        root.addWidget(g_sel)

        # 预测按钮
        self.predict_btn = QPushButton("执行阶段性碘值估算")
        self.predict_btn.setStyleSheet("background:#185fa5;color:white;padding:8px")
        self.predict_btn.clicked.connect(self.run_prediction)
        root.addWidget(self.predict_btn)

        # 结果
        g_res = QGroupBox("预测结果")
        rv = QVBoxLayout(g_res)
        self.result_edit = QTextEdit(); self.result_edit.setReadOnly(True)
        self.result_edit.setFont(QFont("Consolas", 10))
        rv.addWidget(self.result_edit)
        root.addWidget(g_res, stretch=1)

        # 声明
        warn = QLabel("⚠ 该结果基于压实导电响应指纹，用于辅助筛选，不替代标准碘值检测。\n"
                       "当前为阶段性低置信度估计（provisional-rho50-ols-v1）。")
        warn.setStyleSheet("color:#a32d2d;font-weight:bold")
        warn.setWordWrap(True)
        root.addWidget(warn)

    def refresh_groups(self):
        self.iodine_combo.clear()
        records = self.state.batch_records
        if not records:
            QMessageBox.information(self, "提示", "请先在「组汇总」页批量导入CSV"); return
        iodines = sorted({r.get("iodine") for r in records if r.get("iodine") is not None})
        self.iodine_combo.addItems([str(i) for i in iodines])

    def run_prediction(self):
        records = self.state.batch_records
        if not records:
            QMessageBox.information(self, "提示", "无重复组数据"); return
        try:
            iodine = int(self.iodine_combo.currentText())
        except ValueError:
            QMessageBox.warning(self, "提示", "请选择碘值组"); return
        # 选取该碘值、mass_level=2、且 rho_50 可得的曲线
        runs = [r for r in records if r.get("iodine") == iodine and r.get("mass_level") == 2]
        if not runs:
            QMessageBox.warning(self, "提示", f"碘值 {iodine} 无 mass_level=2 曲线"); return
        # 适配预测器输入
        pred_inputs = []
        for r in runs:
            pred_inputs.append({
                "rho_50": r.get("rho_50"),
                "effective_mass_g": r.get("mass_ref_g"),
                "status": r.get("status", "valid"),
                "prediction_allowed": r.get("prediction_allowed", True),
                "file": r["file"],
            })
        domain_map = {"柱状碳": "columnar_carbon", "椰壳碳": "coconut_shell"}
        result = predict_iodine(pred_inputs, self.state.cfg,
                                material_domain=domain_map.get(self.material_domain.currentText(), "columnar_carbon"),
                                particle_size_mm=self.particle_size.value())
        self._render(result, iodine, runs)

    def _render(self, result, iodine, runs):
        lines = []
        lines.append(f"=== 碘值组 {iodine} | {len(runs)} 条候选曲线 ===")
        for r in runs:
            lines.append(f"  {r['file']}: rho_50={_fmt(r.get('rho_50'))}  质量={_fmt(r.get('mass_ref_g'))}g  状态={r.get('status')}")
        lines.append("")
        lines.append(f"状态: {result['status']}")
        lines.append(f"结果类型: {result.get('result_type','-')}")
        lines.append(f"置信度: {result.get('confidence','-')}")
        lines.append(f"模型版本: {result.get('model_version','-')}  R2={_fmt(result.get('model_r2'))}  LOOCV_RMSE={_fmt(result.get('loocv_rmse'))}")
        lines.append(f"有效重复数: {result.get('n_valid_replicates')}")
        lines.append(f"rho_50 组均值: {_fmt(result.get('rho_50_group_mean'))} ± {_fmt(result.get('rho_50_group_sd'))}")
        if result.get("iodine_raw") is not None:
            lines.append(f"碘值(raw): {_fmt(result['iodine_raw'])}")
        lines.append(f"碘值估计(取整到10): {result.get('iodine_estimate') if result.get('iodine_estimate') is not None else '—'}")
        if result.get("interval_95"):
            iv = result["interval_95"]
            lines.append(f"95% 指示区间: [{iv[0]:.0f}, {iv[1]:.0f}]  （区间较宽是当前数据量的真实反映，不隐藏）")
        if result.get("screening_band"):
            sb = result["screening_band"]
            lines.append(f"留一RMSE筛选带: [{sb[0]:.0f}, {sb[1]:.0f}]")
        if result.get("warnings"):
            lines.append("--- 警告 ---")
            for w in result["warnings"]:
                lines.append(f"• {w}")
        self.result_edit.setPlainText("\n".join(lines))
        color = {"predicted": "#0f6e56", "out_of_domain": "#ff9800",
                 "quality_rejected": "#ff9800", "model_unavailable": "#f44336"}.get(result["status"], "#000")
        self.result_edit.setStyleSheet(f"color:{color}")


def _row(*widgets):
    from PyQt5.QtWidgets import QWidget
    w = QWidget(); h = QHBoxLayout(w); h.setContentsMargins(0,0,0,0)
    for x in widgets: h.addWidget(x)
    return w


def _fmt(v):
    if v is None: return "—"
    if isinstance(v, float): return f"{v:.4g}"
    return str(v)
