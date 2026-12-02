"""组汇总页：批量导入历史 CSV 文件夹，逐曲线复算，组级均值±SD + outlier 标记 + 质量校正。"""
from __future__ import annotations

import json
from pathlib import Path

from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QFileDialog,
                             QLabel, QGroupBox, QSplitter, QTableWidget, QTableWidgetItem,
                             QHeaderView, QMessageBox, QComboBox)
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor

from app.core import loader as loader_mod
from app.core.cleaning import run_cleaning
from app.core.features import calculate_metrics
from app.core.grouping import fit_mass_models, apply_mass_correction, summarize_by
from app.core.audit import audit_group
from app.core.pipeline import analyze_csv
from app.ui.widgets.plot_canvas import PlotCanvas

SUMMARY_FIELDS = [
    ("n_files", "n"), ("rho_50_mean", "rho_50均值"), ("rho_50_sd", "rho_50 sd"),
    ("rho_80_mean", "rho_80均值"), ("v_20_80_mean", "v_20_80均值"),
    ("k_eff_mean", "k_eff均值"), ("sigma_plateau_mean", "平台电导率"),
    ("sigma_plateau_corr_30g_mean", "校正平台(30g)"),
]


class GroupTab(QWidget):
    def __init__(self, state, main_window):
        super().__init__()
        self.state = state
        self.mw = main_window
        self.records = []
        self.models = []
        self._init_ui()

    def _init_ui(self):
        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.import_btn = QPushButton("导入CSV文件夹")
        self.import_btn.clicked.connect(self.import_folder)
        self.group_by = QComboBox()
        self.group_by.addItems(["按碘值(mass_level=2)", "按碘值+质量等级"])
        bar.addWidget(self.import_btn); bar.addWidget(self.group_by)
        bar.addStretch(); bar.addWidget(QLabel("历史拟合快照(预配置)："))
        self.model_btn = QPushButton("加载/查看")
        self.model_btn.clicked.connect(self._show_models)
        bar.addWidget(self.model_btn)
        root.addLayout(bar)

        splitter = QSplitter(Qt.Vertical)
        # 上：逐文件记录
        g_rec = QGroupBox("逐曲线指标")
        rl = QVBoxLayout(g_rec)
        self.rec_tbl = QTableWidget(0, 9)
        self.rec_tbl.setHorizontalHeaderLabels(
            ["文件", "碘值", "mass_level", "rho_50", "rho_80", "v_20_80",
             "k_eff", "平台", "outlier"])
        self.rec_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        rl.addWidget(self.rec_tbl)
        splitter.addWidget(g_rec)

        # 下：组汇总 + 散点
        bot = QWidget()
        bl = QHBoxLayout(bot)
        g_sum = QGroupBox("组汇总（均值±SD）")
        sl = QVBoxLayout(g_sum)
        self.sum_tbl = QTableWidget(0, len(SUMMARY_FIELDS))
        self.sum_tbl.setHorizontalHeaderLabels([f[1] for f in SUMMARY_FIELDS])
        self.sum_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        sl.addWidget(self.sum_tbl)
        self.audit_lbl = QLabel("组审计：(待导入)")
        self.audit_lbl.setStyleSheet("color:gray")
        self.audit_lbl.setWordWrap(True)
        sl.addWidget(self.audit_lbl)
        bl.addWidget(g_sum, stretch=1)
        self.canvas = PlotCanvas(self, width=5, height=4)
        bl.addWidget(self.canvas, stretch=1)
        splitter.addWidget(bot)
        splitter.setSizes([300, 300])
        root.addWidget(splitter)

    def import_folder(self):
        d = QFileDialog.getExistingDirectory(self, "选择CSV文件夹")
        if not d: return
        files = sorted(Path(d).glob("*.csv"))
        if not files:
            QMessageBox.information(self, "提示", "该目录无CSV文件"); return
        self.records = []
        for path in files:
            try:
                analysis = analyze_csv(path, self.state.cfg)
            except Exception as exc:  # noqa: BLE001
                self.mw.log(f"跳过 {path.name}: {exc}"); continue
            if analysis.metrics is None:
                self.mw.log(f"跳过 {path.name}: {analysis.error_code}"); continue
            rec = {"file": path.name, "mass_ref_g": analysis.effective_mass_g}
            rec.update(analysis.load_info.get("filename_meta") or loader_mod.load_csv(path).filename_meta)
            rec.update(analysis.metrics)
            rec["status"] = analysis.status
            rec["prediction_allowed"] = analysis.prediction_allowed
            self.records.append(rec)
        if not self.records:
            QMessageBox.warning(self, "提示", "无有效曲线"); return
        # 质量校正（现场拟合，预配置接口：替换 models 即用快照）
        self.models = fit_mass_models(self.records, self.state.cfg)
        apply_mass_correction(self.records, self.models, self.state.cfg)
        self.state.batch_records = self.records
        self._render()
        self.mw.log(f"批量分析完成：{len(self.records)} 条曲线")

    def _render(self):
        # outlier 集合
        audit = audit_group(self.records, self.state.cfg)
        outlier_files = {a["details"].split()[0] for a in audit if a["type"] == "curve_range_outlier"}
        self.rec_tbl.setRowCount(len(self.records))
        for i, r in enumerate(self.records):
            row = [r["file"], str(r.get("iodine","")), str(r.get("mass_level","")),
                   _fmt(r.get("rho_50")), _fmt(r.get("rho_80")), _fmt(r.get("v_20_80")),
                   _fmt(r.get("k_eff")), _fmt(r.get("sigma_plateau"))]
            for j, v in enumerate(row):
                self.rec_tbl.setItem(i, j, QTableWidgetItem(v))
            cell = QTableWidgetItem("⚠" if r["file"] in outlier_files else "")
            cell.setForeground(QColor("#f44336"))
            self.rec_tbl.setItem(i, 8, cell)

        # 组汇总
        mode = self.group_by.currentIndex()
        if mode == 0:
            l2 = [r for r in self.records if r.get("mass_level") == 2]
            groups = summarize_by(l2, key_fn=lambda r: r.get("iodine"))
        else:
            groups = summarize_by(self.records, key_fn=lambda r: (r.get("iodine"), r.get("mass_level")))
        self.sum_tbl.setRowCount(len(groups))
        for i, g in enumerate(groups):
            for j, (key, _) in enumerate(SUMMARY_FIELDS):
                v = g.get(key)
                self.sum_tbl.setItem(i, j, QTableWidgetItem(_fmt(v)))

        audit_lines = []
        for a in audit:
            audit_lines.append(f"[{a['type']}] I{a.get('iodine','')} level{a.get('mass_level','')}: {a['details']}")
        self.audit_lbl.setText("组审计：\n" + "\n".join(audit_lines) if audit_lines else "组审计：无")
        self.audit_lbl.setStyleSheet("color:#555")

        # 散点：rho_50 vs 碘值（仅 mass_level=2）
        l2 = [r for r in self.records if r.get("mass_level") == 2 and r.get("rho_50") is not None]
        if l2:
            self.canvas.plot_scatter(
                [r.get("iodine",0) for r in l2], [r["rho_50"] for r in l2],
                [r["file"] for r in l2], highlight=outlier_files,
                xlabel="碘值", ylabel="rho_50", title="固定中质量 rho_50 vs 碘值")

    def _show_models(self):
        if not self.models:
            QMessageBox.information(self, "提示", "尚无质量校正模型（先批量导入）"); return
        txt = "\n".join(
            f"I{m['iodine']}: {m['recommended_model']}  线性r2={_fmt(m.get('linear_r2'))}  幂r2={_fmt(m.get('power_r2'))}"
            for m in self.models)
        QMessageBox.information(self, "质量校正模型（现场拟合/预配置）", txt)


def _fmt(v):
    if v is None: return "—"
    if isinstance(v, float): return f"{v:.4g}"
    return str(v)
