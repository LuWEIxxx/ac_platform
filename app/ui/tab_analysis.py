"""单曲线分析页：导入 CSV / 接收采集结果，清洗审计 + 指纹 + 三曲线视图。"""
from __future__ import annotations

import json
from pathlib import Path

from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QFileDialog,
                             QLabel, QGroupBox, QTableWidget, QTableWidgetItem, QSplitter,
                             QCheckBox, QMessageBox, QHeaderView)
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor

from app.core.pipeline import analyze_csv
from app.ui.widgets.plot_canvas import PlotCanvas


METRIC_DISPLAY = [
    ("points_used", "有效点数"), ("outliers_removed", "3σ剔除"),
    ("rho_min", "密度最小"), ("rho_max", "密度最大"), ("rho_span", "密度跨度"),
    ("sigma_min", "电导率最小"), ("sigma_max", "电导率最大"), ("sigma_span", "电导率跨度"),
    ("sigma_plateau", "平台电导率"), ("plateau_cv_percent", "平台CV(%)"),
    ("rho_50", "rho_50(主)"), ("rho_50_abs", "rho_50绝对"),
    ("rho_20", "rho_20"), ("rho_20_abs", "rho_20绝对"),
    ("rho_80", "rho_80"), ("rho_80_abs", "rho_80绝对"),
    ("v_20_80", "v_20_80"), ("k_eff", "k_eff"), ("k_eff_r2", "k_eff R2"), ("k_eff_points", "k_eff点数"),
]


class AnalysisTab(QWidget):
    def __init__(self, state, main_window):
        super().__init__()
        self.state = state
        self.mw = main_window
        self.analysis = None
        self._init_ui()

    def _init_ui(self):
        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.import_btn = QPushButton("导入CSV")
        self.import_btn.clicked.connect(self.import_csv)
        self.export_btn = QPushButton("导出分析JSON")
        self.export_btn.clicked.connect(self.export_json)
        self.status_lbl = QLabel("尚未分析")
        self.status_lbl.setStyleSheet("color:gray")
        bar.addWidget(self.import_btn); bar.addWidget(self.export_btn)
        bar.addStretch(); bar.addWidget(self.status_lbl)
        root.addLayout(bar)

        splitter = QSplitter(Qt.Vertical)

        # 上：审计 + 指纹
        top = QWidget()
        tl = QHBoxLayout(top)
        g_audit = QGroupBox("清洗审计")
        al = QVBoxLayout(g_audit)
        self.counts_tbl = QTableWidget(0, 2)
        self.counts_tbl.setHorizontalHeaderLabels(["阶段", "点数"])
        self.counts_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.audit_tbl = QTableWidget(0, 3)
        for col, name in enumerate(["级别", "代码", "说明"]):
            self.audit_tbl.setHorizontalHeaderItem(col, QTableWidgetItem(name))
        self.audit_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        al.addWidget(QLabel("各阶段删除点数")); al.addWidget(self.counts_tbl)
        al.addWidget(QLabel("门控与审计")); al.addWidget(self.audit_tbl)
        tl.addWidget(g_audit)

        g_feat = QGroupBox("分析结果")
        fl = QVBoxLayout(g_feat)
        self.feat_tbl = QTableWidget(0, 2)
        self.feat_tbl.setHorizontalHeaderLabels(["指标", "值"])
        self.feat_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.feat_tbl.setColumnWidth(0, 160)
        fl.addWidget(self.feat_tbl)
        tl.addWidget(g_feat)
        splitter.addWidget(top)

        # 下：曲线 + 控件
        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        ctrl = QHBoxLayout()
        self.show_raw = QCheckBox("显示原始点"); self.show_raw.setChecked(True)
        self.show_rejected = QCheckBox("显示剔除点"); self.show_rejected.setChecked(True)
        self.plot_density_btn = QPushButton("密度-电导率")
        self.plot_norm_btn = QPushButton("归一化曲线")
        self.plot_keff_btn = QPushButton("k_eff拟合段")
        self.plot_density_btn.clicked.connect(self._plot_density)
        self.plot_norm_btn.clicked.connect(self._plot_normalized)
        self.plot_keff_btn.clicked.connect(self._plot_keff)
        for b in (self.show_raw, self.show_rejected): ctrl.addWidget(b)
        ctrl.addStretch()
        for b in (self.plot_density_btn, self.plot_norm_btn, self.plot_keff_btn):
            b.setStyleSheet("background:#185fa5;color:white")
            ctrl.addWidget(b)
        bl.addLayout(ctrl)
        self.canvas = PlotCanvas(self, width=10, height=4.5)
        bl.addWidget(self.canvas)
        splitter.addWidget(bottom)
        splitter.setSizes([300, 400])
        root.addWidget(splitter)

    def import_csv(self):
        p, _ = QFileDialog.getOpenFileName(self, "导入CSV", "", "CSV (*.csv)")
        if not p: return
        try:
            analysis = analyze_csv(p, self.state.cfg)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "错误", f"分析失败: {exc}"); return
        self.load_analysis(analysis)

    def load_analysis(self, analysis):
        self.analysis = analysis
        if analysis.status == "invalid":
            self.status_lbl.setText(f"状态: invalid ({analysis.error_code})")
            self.status_lbl.setStyleSheet("color:#f44336")
        elif analysis.status == "warning":
            self.status_lbl.setText("状态: warning（可显示，需复核）")
            self.status_lbl.setStyleSheet("color:#ff9800")
        else:
            self.status_lbl.setText("状态: valid")
            self.status_lbl.setStyleSheet("color:#4caf50")

        # 审计点数
        counts = analysis.counts
        rows = [("原始数值点", counts["numeric_points"]), ("前向段", counts["forward_points"]),
                ("卸载剔除", counts["removed_unloading"]), ("超8500g剔除", counts["removed_overweight"]),
                ("电阻尖峰剔除", counts["removed_resistance_spikes"]),
                ("非正值剔除", counts["removed_nonpositive"]),
                ("3σ剔除", counts["removed_residual_3sigma"]), ("最终使用点", counts["points_used"])]
        self.counts_tbl.setRowCount(len(rows))
        for i, (k, v) in enumerate(rows):
            self.counts_tbl.setItem(i, 0, QTableWidgetItem(k))
            self.counts_tbl.setItem(i, 1, QTableWidgetItem(str(v)))

        # 门控审计
        self.audit_tbl.setRowCount(len(analysis.audit))
        for i, item in enumerate(analysis.audit):
            color = {"info": "#0f6e56", "warning": "#ff9800", "error": "#f44336"}.get(item["severity"], "#000")
            cell = QTableWidgetItem(item["severity"]); cell.setForeground(QColor(color))
            self.audit_tbl.setItem(i, 0, cell)
            self.audit_tbl.setItem(i, 1, QTableWidgetItem(item["code"]))
            self.audit_tbl.setItem(i, 2, QTableWidgetItem(item["message"]))

        # 指纹
        m = analysis.metrics or {}
        self.feat_tbl.setRowCount(len(METRIC_DISPLAY))
        for i, (key, label) in enumerate(METRIC_DISPLAY):
            v = m.get(key)
            if isinstance(v, float):
                txt = f"{v:.6g}"
            elif v is None:
                txt = "—"
            else:
                txt = str(v)
            self.feat_tbl.setItem(i, 0, QTableWidgetItem(label))
            self.feat_tbl.setItem(i, 1, QTableWidgetItem(txt))
        if not m:
            return
        self._plot_density()

    def _curve_inputs(self):
        m = self.analysis.metrics or {}
        cleaned = self.analysis.curves.get("cleaned", [])
        raw = None
        if self.show_raw.isChecked():
            raw = [(p["density"], p["conductivity"]) for p in cleaned]
        rejected = [(r["source_index"], r["reason_code"]) for r in self.analysis.curves.get("rejected", [])]
        return m, cleaned, raw, rejected

    def _plot_density(self):
        if not self.analysis or not self.analysis.metrics: return
        m, cleaned, raw, rejected = self._curve_inputs()
        crossings = {"50%": m.get("rho_50_abs"), "20%": m.get("rho_20_abs"), "80%": m.get("rho_80_abs")}
        self.canvas.plot_density_conductivity(cleaned, raw=None, rejected=None,
                                              crossing_points=crossings)

    def _plot_normalized(self):
        if not self.analysis or not self.analysis.metrics: return
        self.canvas.plot_normalized(self.analysis.curves.get("normalized", []))

    def _plot_keff(self):
        if not self.analysis or not self.analysis.metrics: return
        self.canvas.plot_keff_segment(self.analysis.curves.get("cleaned", []),
                                      self.analysis.metrics, self.state.cfg)

    def export_json(self):
        if not self.analysis:
            QMessageBox.information(self, "提示", "尚无分析结果"); return
        p, _ = QFileDialog.getSaveFileName(self, "导出分析JSON", "", "JSON (*.json)")
        if not p: return
        payload = {
            "run_id": self.analysis.run_id, "source_file": self.analysis.source_file,
            "status": self.analysis.status, "error_code": self.analysis.error_code,
            "counts": self.analysis.counts, "metrics": self.analysis.metrics,
            "audit": self.analysis.audit, "provenance": self.analysis.provenance,
            "load_info": self.analysis.load_info,
            "effective_mass_g": self.analysis.effective_mass_g,
            "metadata_mass_g": self.analysis.metadata_mass_g,
        }
        Path(p).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.mw.log(f"已导出: {p}")
