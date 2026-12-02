"""PyQt5 主窗口：四选项卡容器。"""
from __future__ import annotations

import sys
from pathlib import Path

from PyQt5.QtWidgets import (QApplication, QMainWindow, QTabWidget, QStatusBar,
                             QAction, QMessageBox)
from PyQt5.QtGui import QIcon

from app.ui.state import AppState
from app.ui.tab_acquisition import AcquisitionTab
from app.ui.tab_analysis import AnalysisTab
from app.ui.tab_group import GroupTab
from app.ui.tab_prediction import PredictionTab


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("活性炭数据采集与分析平台")
        self.resize(1280, 820)
        self.state = AppState()

        tabs = QTabWidget()
        self.tab_acq = AcquisitionTab(self.state, self)
        self.tab_ana = AnalysisTab(self.state, self)
        self.tab_grp = GroupTab(self.state, self)
        self.tab_pre = PredictionTab(self.state, self)
        tabs.addTab(self.tab_acq, "采集")
        tabs.addTab(self.tab_ana, "单曲线分析")
        tabs.addTab(self.tab_grp, "组汇总")
        tabs.addTab(self.tab_pre, "预测")
        self.setCentralWidget(tabs)
        self.setStatusBar(QStatusBar())

        self._build_menu()

    def _build_menu(self):
        menubar = self.menuBar()
        m = menubar.addMenu("文件")
        a = QAction("设置数据目录", self)
        a.triggered.connect(self.tab_acq.choose_data_dir)
        m.addAction(a)
        m.addSeparator()
        a = QAction("退出", self)
        a.triggered.connect(self.close)
        m.addAction(a)

        m = menubar.addMenu("帮助")
        a = QAction("关于", self)
        a.triggered.connect(self._about)
        m.addAction(a)

    def _about(self):
        QMessageBox.about(
            self, "关于",
            "活性炭数据采集、处理分析与预测一体化平台\n"
            f"标定版本: {self.state.cfg.calibration_version}\n"
            f"算法版本: {self.state.cfg.features_version}\n"
            "预测器: provisional-rho50-ols-v1 (research_screening / low)\n"
            "该预测结果用于辅助筛选，不替代标准碘值检测。"
        )

    def log(self, msg: str):
        self.statusBar().showMessage(msg, 8000)


def main():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
