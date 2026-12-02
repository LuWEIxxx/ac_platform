"""采集页：元数据表单 + 串口/模拟器二选一 + 实时仪表 + 实时曲线 + 指令 + 即采即析。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pyqtgraph as pg
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
                             QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox, QCheckBox,
                             QPushButton, QGroupBox, QFileDialog, QMessageBox, QSplitter,
                             QTableWidget, QTableWidgetItem, QHeaderView)
from PyQt5.QtCore import Qt, QTimer

from app.acquisition import serial_thread, simulator
from app.acquisition.recorder import RunRecorder
from app.core.pipeline import analyze_points


class AcquisitionTab(QWidget):
    def __init__(self, state, main_window):
        super().__init__()
        self.state = state
        self.mw = main_window
        self.thread = None                  # SerialThread | SimulatorThread
        self.recorder = None
        self._temp = None                  # 最近有效温度
        self._hum = None                   # 最近有效湿度
        self.is_recording = False
        self.weight_buf = []
        self.curve_data = []                # [(density, conductivity)]
        self._init_ui()
        self.refresh_ports()
        self.port_timer = QTimer(self)
        self.port_timer.timeout.connect(self.refresh_ports)
        self.port_timer.start(3000)

    def _init_ui(self):
        root = QVBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)

        # ---- 左：控制面板 ----
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setSpacing(10)

        # 元数据表单
        g_meta = QGroupBox("实验元数据")
        form = QFormLayout(g_meta)
        self.sample_id = QLineEdit()
        self.material_domain = QComboBox()
        self.material_domain.addItems(["柱状碳", "椰壳碳"])
        self.material_domain.setCurrentText("柱状碳")
        self.particle_size = QDoubleSpinBox(); self.particle_size.setRange(0, 20); self.particle_size.setValue(2.0); self.particle_size.setSingleStep(0.1)
        self.iodine_ref = QSpinBox(); self.iodine_ref.setRange(0, 2000); self.iodine_ref.setValue(900)
        self.mass_level = QComboBox(); self.mass_level.addItems(["1", "2", "3"])
        self.mass_level.setCurrentText("2")
        self.replicate = QSpinBox(); self.replicate.setRange(1, 9); self.replicate.setValue(1)
        self.metadata_mass = QDoubleSpinBox(); self.metadata_mass.setRange(0, 200); self.metadata_mass.setValue(26.0); self.metadata_mass.setSingleStep(0.1); self.metadata_mass.setDecimals(2)
        self.effective_mass = QDoubleSpinBox(); self.effective_mass.setRange(0, 200); self.effective_mass.setValue(26.0); self.effective_mass.setSingleStep(0.1); self.effective_mass.setDecimals(2)
        self.operator = QLineEdit()
        self.is_calib = QCheckBox("标定样品")
        form.addRow("样品编号", self.sample_id)
        form.addRow("活性炭类型", self.material_domain)
        form.addRow("粒径(mm)", self.particle_size)
        form.addRow("标称碘值", self.iodine_ref)
        form.addRow("质量等级", self.mass_level)
        form.addRow("重复序号", self.replicate)
        form.addRow("参考质量(g)", self.metadata_mass)
        form.addRow("有效质量(g)", self.effective_mass)
        form.addRow("操作者", self.operator)
        form.addRow(self.is_calib)
        ll.addWidget(g_meta)

        # 数据源
        g_src = QGroupBox("数据源")
        sl = QVBoxLayout(g_src)
        self.src_combo = QComboBox(); self.src_combo.addItems(["真实串口", "模拟器(回放CSV)"])
        self.port_combo = QComboBox()
        self.refresh_btn = QPushButton("刷新串口")
        self.refresh_btn.clicked.connect(self.refresh_ports)
        self.sim_path_btn = QPushButton("选择模拟CSV...")
        self.sim_path_btn.clicked.connect(self.choose_sim_file)
        self.sim_path_label = QLabel("未选择")
        self.sim_path_label.setStyleSheet("color:gray")
        self.sim_speed = QDoubleSpinBox(); self.sim_speed.setRange(0.1, 20); self.sim_speed.setValue(1.0); self.sim_speed.setSingleStep(0.5)
        self.connect_btn = QPushButton("连接")
        self.connect_btn.setStyleSheet("background:#4caf50;color:white")
        self.connect_btn.clicked.connect(self.toggle_connection)
        sl.addWidget(QLabel("来源"))
        sl.addWidget(self.src_combo)
        sl.addWidget(QLabel("串口"))
        sl.addWidget(self.port_combo)
        sl.addWidget(self.refresh_btn)
        sl.addWidget(self.sim_path_btn)
        sl.addWidget(self.sim_path_label)
        sl.addWidget(QLabel("回放倍速"))
        sl.addWidget(self.sim_speed)
        sl.addWidget(self.connect_btn)
        ll.addWidget(g_src)

        # 指令
        g_cmd = QGroupBox("下位机指令")
        cl = QVBoxLayout(g_cmd)
        row1 = QHBoxLayout()
        self.zero_btn = QPushButton("重量清零(@1)")
        self.reset_btn = QPushButton("复位(@1)")
        self.ready_btn = QPushButton("就绪(@2)")
        for b in (self.zero_btn, self.reset_btn, self.ready_btn):
            b.setEnabled(False); row1.addWidget(b)
        self.zero_btn.clicked.connect(lambda: self.thread and self.thread.send_zero_command())
        self.reset_btn.clicked.connect(lambda: self.thread and self.thread.send_reset_command())
        self.ready_btn.clicked.connect(lambda: self.thread and self.thread.send_ready_command())
        cl.addLayout(row1)
        self.new_btn = QPushButton("新建CSV文件"); self.new_btn.setEnabled(False)
        self.record_btn = QPushButton("开始记录"); self.record_btn.setEnabled(False)
        self.record_btn.setStyleSheet("background:#ff9800;color:white")
        self.stop_btn = QPushButton("停止并分析"); self.stop_btn.setEnabled(False)
        self.stop_btn.setStyleSheet("background:#f44336;color:white")
        self.new_btn.clicked.connect(self.create_new_file)
        self.record_btn.clicked.connect(self.toggle_recording)
        self.stop_btn.clicked.connect(self.stop_and_analyze)
        cl.addWidget(self.new_btn); cl.addWidget(self.record_btn); cl.addWidget(self.stop_btn)
        ll.addWidget(g_cmd)
        ll.addStretch()
        splitter.addWidget(left)

        # ---- 右：仪表 + 曲线 ----
        right = QWidget()
        rl = QVBoxLayout(right)
        # 实时仪表
        g_disp = QGroupBox("实时数据")
        dl = QHBoxLayout(g_disp)
        self.lbl_resistance = BigLabel("#FF5722", "电阻")
        self.lbl_weight = BigLabel("#2196F3", "重量(g)")
        self.lbl_distance = BigLabel("#4CAF50", "距离")
        self.lbl_pressure = BigLabel("#854f0b", "压力(MPa)")
        self.lbl_env = BigLabel("#0c447c", "温/湿度")
        for w in (self.lbl_resistance, self.lbl_weight, self.lbl_distance,
                  self.lbl_pressure, self.lbl_env):
            dl.addWidget(w)
        rl.addWidget(g_disp)

        # 实时曲线：电导率(纵) vs 密度(横)
        pg.setConfigOption("background", "w")
        pg.setConfigOption("foreground", "k")
        self.plot = pg.PlotWidget()
        self.plot.setLabel("left", "电导率")
        self.plot.setLabel("bottom", "密度 (g/cm³)")
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        # 坐标轴自动适配数据范围（参考分析页 matplotlib auto axis 行为），
        # 不锁 0：密度/电导率本身为正，强制从 0 起会让 0.48 量级数据压成一点
        self.plot.enableAutoRange(x=True, y=True)
        self.plot.setAutoVisible(x=True, y=True)
        self.curve = self.plot.plot(pen=pg.mkPen("#0f6e56", width=2),
                                    symbol=None, symbolSize=4)
        rl.addWidget(self.plot, stretch=2)

        self.status_label = QLabel("就绪：请连接数据源")
        self.status_label.setStyleSheet("color:gray")
        rl.addWidget(self.status_label)
        splitter.addWidget(right)
        splitter.setSizes([380, 760])
        root.addWidget(splitter)

    def refresh_ports(self):
        if self.src_combo.currentText() == "真实串口":
            cur = self.port_combo.currentText()
            self.port_combo.clear()
            ports = serial_thread.list_serial_ports()
            self.port_combo.addItems(ports or ["无可用串口"])
            if cur and cur in ports:
                self.port_combo.setCurrentText(cur)
            ch340 = serial_thread.auto_detect_ch340()
            if ch340 and not cur:
                self.port_combo.setCurrentText(ch340)

    def choose_data_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择数据保存目录", str(self.state.data_dir))
        if d:
            self.state.set_data_dir(d)
            self.mw.log(f"数据目录: {d}")

    def choose_sim_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "选择模拟回放CSV", "", "CSV (*.csv)")
        if p:
            self.sim_path_label.setText(Path(p).name)
            self.sim_path_label.setStyleSheet("color:#2196F3")
            self._sim_path = p

    def toggle_connection(self):
        if self.thread is not None:
            self.thread.stop()
            self.thread = None
            self.connect_btn.setText("连接"); self.connect_btn.setStyleSheet("background:#4caf50;color:white")
            self.new_btn.setEnabled(False); self.record_btn.setEnabled(False); self.stop_btn.setEnabled(False)
            for b in (self.zero_btn, self.reset_btn, self.ready_btn): b.setEnabled(False)
            self.status_label.setText("已断开")
            return
        if self.src_combo.currentText() == "模拟器(回放CSV)":
            p = getattr(self, "_sim_path", None)
            if not p:
                QMessageBox.warning(self, "提示", "请先选择模拟回放CSV"); return
            self.thread = simulator.SimulatorThread(p, interval_ms=100, speed=float(self.sim_speed.value()))
        else:
            port = self.port_combo.currentText()
            if not port or port == "无可用串口":
                QMessageBox.warning(self, "提示", "无可用串口"); return
            self.thread = serial_thread.SerialThread(port)
        self.thread.data_signal.connect(self.on_data)
        self.thread.env_signal.connect(self.on_env)
        self.thread.log_signal.connect(self.on_log)
        self.thread.start()
        self.connect_btn.setText("断开"); self.connect_btn.setStyleSheet("background:#f44336;color:white")
        self.new_btn.setEnabled(True)
        for b in (self.zero_btn, self.reset_btn, self.ready_btn): b.setEnabled(True)
        self.status_label.setText("已连接")

    def on_data(self, resistance, weight, distance):
        self.lbl_resistance.set_value(f"{resistance}")
        self.lbl_weight.set_value(f"{weight:.1f}")
        self.lbl_distance.set_value(f"{distance}")
        pres = self.state.cfg.geometry.pressure_mpa(max(weight, 0))
        self.lbl_pressure.set_value(f"{pres:.4f}")
        self.weight_buf.append(weight)
        if len(self.weight_buf) > 1500: self.weight_buf.pop(0)
        # 实时电导率-密度曲线：用表单有效质量重算（无形变修正 offset 769）
        eff_mass = self.effective_mass.value()
        density = self.state.cfg.geometry.recalc_density(eff_mass, distance)
        conductivity = self.state.cfg.geometry.recalc_conductivity(distance, resistance)
        if density > 0 and conductivity > 0:
            self.curve_data.append((density, conductivity))
            if len(self.curve_data) > 3000: self.curve_data = self.curve_data[-3000:]
            self.curve.setData([d[0] for d in self.curve_data],
                               [d[1] for d in self.curve_data])
            # 坐标轴自动适配数据范围（与分析页 matplotlib auto axis 一致）
            self.plot.autoRange()
        if self.is_recording and self.recorder:
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            self.recorder.append_point(ts, resistance, weight, distance,
                                       self._temp, self._hum)

    def on_env(self, humidity, temperature):
        # 真实采集偶发异常值（如温度 5486、湿度 0）视为无效，不覆盖上次有效值
        temp_ok = isinstance(temperature, (int, float)) and -20 <= temperature <= 80
        hum_ok = isinstance(humidity, (int, float)) and 0 < humidity <= 100
        if temp_ok: self._temp = int(temperature)
        if hum_ok: self._hum = int(humidity)
        temp_disp = self._temp if temp_ok else "—"
        hum_disp = self._hum if hum_ok else "—"
        self.lbl_env.set_value(f"{temp_disp}°C / {hum_disp}%")
        if temp_ok or hum_ok:
            self.mw.log(f"温湿度更新: {temp_disp}°C / {hum_disp}%")

    def on_log(self, msg):
        self.mw.log(msg); self.status_label.setText(msg)

    def _meta_dict(self):
        domain_map = {"柱状碳": "columnar_carbon", "椰壳碳": "coconut_shell"}
        return {
            "sample_id": self.sample_id.text(),
            "material_domain": domain_map.get(self.material_domain.currentText(), "columnar_carbon"),
            "particle_size_mm": self.particle_size.value(),
            "iodine_reference": self.iodine_ref.value(),
            "mass_level": int(self.mass_level.currentText()),
            "replicate": self.replicate.value(),
            "metadata_mass_g": self.metadata_mass.value(),
            "effective_mass_g": self.effective_mass.value(),
            "operator": self.operator.text(),
            "is_calibration_sample": self.is_calib.isChecked(),
            "sampling_interval_ms": 100,
            "motor_speed_mm_s": 0.5,
        }

    def create_new_file(self):
        meta = self._meta_dict()
        stem = f"{meta['iodine_reference']}-{meta['mass_level']}-{meta['replicate']}"
        meta["filename"] = stem
        self.recorder = RunRecorder(self.state.data_dir, meta, self.state.cfg)
        try:
            path = self.recorder.start()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "错误", f"创建文件失败: {exc}"); return
        self.curve_data = []             # 新 run 清空曲线缓冲
        self.curve.setData([], [])
        self.mw.log(f"新建文件: {path.name}")
        self.record_btn.setEnabled(True)
        self.status_label.setText(f"当前文件: {path.name}")

    def toggle_recording(self):
        if not self.is_recording:
            if self.thread and hasattr(self.thread, "send_start_recording_command"):
                self.thread.send_start_recording_command()
            self.is_recording = True
            self.record_btn.setText("暂停记录")
            self.record_btn.setStyleSheet("background:#f44336;color:white")
            self.new_btn.setEnabled(False); self.stop_btn.setEnabled(True)
            self.mw.log("开始记录数据")
        else:
            self.is_recording = False
            self.record_btn.setText("继续记录")
            self.record_btn.setStyleSheet("background:#ff9800;color:white")
            self.mw.log("暂停记录")

    def stop_and_analyze(self):
        self.is_recording = False
        self.record_btn.setText("开始记录"); self.record_btn.setEnabled(False)
        self.stop_btn.setEnabled(False); self.new_btn.setEnabled(True)
        if self.recorder:
            self.recorder.finish()
            self.mw.log(f"记录完成: {self.recorder.n_points} 点 -> {self.recorder.csv_path.name}")
        # 即采即析：把采集点交给 core
        if self.recorder and self.recorder.n_points >= 20:
            from app.core.loader import LoadResult, RawPoint
            load = LoadResult(metadata_mass_g=self.recorder.meta["metadata_mass_g"])
            # 从原始 CSV 重新加载以保证与磁盘一致
            from app.core import loader as loader_mod
            try:
                load = loader_mod.load_csv(self.recorder.csv_path)
            except Exception as exc:  # noqa: BLE001
                self.mw.log(f"重新加载失败: {exc}")
            analysis = analyze_csv(self.recorder.csv_path, self.state.cfg,
                                   effective_mass_override=self.recorder.meta["effective_mass_g"])
            self.state.last_live_points = load.points
            self.state.last_live_effective_mass = self.recorder.meta["effective_mass_g"]
            self.state.last_live_meta = self.recorder.meta
            self.mw.log(f"分析完成: 状态={analysis.status}, points_used={analysis.counts['points_used']}")
            # 跳转到分析页
            self.mw.findChild(QWidget) and None
            tabs = self.parent().parent()
            tabs.setCurrentIndex(1)
            self.mw.tab_ana.load_analysis(analysis)
        self.recorder = None


class BigLabel(QWidget):
    def __init__(self, color, title):
        super().__init__()
        v = QVBoxLayout(self); v.setAlignment(Qt.AlignCenter)
        self.title = QLabel(title); self.title.setAlignment(Qt.AlignCenter)
        self.title.setStyleSheet(f"color:{color};font-weight:bold")
        self.value = QLabel("—"); self.value.setAlignment(Qt.AlignCenter)
        self.value.setStyleSheet(f"color:{color};font-size:20px;font-weight:bold")
        v.addWidget(self.title); v.addWidget(self.value)

    def set_value(self, text):
        self.value.setText(text)
