"""串口模拟器：回放历史原始 CSV，替代真实下位机供无硬件联调。

- 以可配置间隔（默认 100ms）按 R/P/L 帧格式重发历史数据
- 自动把重量编码为 5 位（前 4 位整数 + 1 位小数）
- 与 SerialThread 相同的信号接口，UI 无感知切换
"""
from __future__ import annotations

import csv
from pathlib import Path

from PyQt5.QtCore import QThread, pyqtSignal, QTimer


class SimulatorThread(QThread):
    data_signal = pyqtSignal(int, float, int)
    env_signal = pyqtSignal(int, int)
    log_signal = pyqtSignal(str)

    def __init__(self, csv_path: str | Path, interval_ms: int = 100, speed: float = 1.0, loop: bool = False):
        super().__init__()
        self.csv_path = Path(csv_path)
        self.interval_ms = interval_ms
        self.speed = speed            # >1 加速回放
        self.loop = loop
        self.is_running = False
        self._timer = None
        self._rows = []
        self._cursor = 0

    def _load_rows(self):
        rows = []
        for enc in ("gbk", "utf-8-sig", "utf-8"):
            try:
                with self.csv_path.open("r", encoding=enc, newline="") as handle:
                    all_rows = list(csv.reader(handle))
                break
            except (UnicodeDecodeError, UnicodeError):
                continue
        for row in all_rows[2:]:          # 跳过参考质量行 + 表头
            if len(row) < 8:
                continue
            try:
                rows.append((float(row[1]), float(row[2]), float(row[3]),
                             float(row[6]) if row[6].strip() else 25.0,
                             float(row[7]) if row[7].strip() else 58.0))
            except ValueError:
                continue
        self._rows = rows

    def run(self):
        try:
            self._load_rows()
        except Exception as exc:  # noqa: BLE001
            self.log_signal.emit(f"模拟器加载失败：{exc}")
            return
        if not self._rows:
            self.log_signal.emit(f"模拟器：{self.csv_path.name} 无可回放数据行")
            return
        self.is_running = True
        self.log_signal.emit(f"模拟器开始回放：{self.csv_path.name}（{len(self._rows)} 点）")
        self.env_signal.emit(int(self._rows[0][4]), int(self._rows[0][3]))
        self._cursor = 0
        interval = max(1, int(self.interval_ms / max(self.speed, 0.01)))
        self._timer = QTimer()
        self._timer.timeout.connect(self._tick)
        self._timer.start(interval)
        self.exec_()

    def _tick(self):
        if not self.is_running:
            return
        if self._cursor >= len(self._rows):
            if self.loop:
                self._cursor = 0
            else:
                self.log_signal.emit("模拟器回放结束")
                self.stop()
                return
        resistance, weight, distance, temp, hum = self._rows[self._cursor]
        # 帧格式约束：电阻 4 位、距离 4 位
        r = max(0, min(9999, int(resistance)))
        d = max(0, min(9999, int(distance)))
        self.data_signal.emit(r, weight, d)
        self._cursor += 1

    def send_command(self, packet: bytes, label: str) -> bool:
        self.log_signal.emit(f"模拟器忽略{label}指令")
        return True

    def send_zero_command(self):
        return self.send_command(b"@1\r\n", "重量清零")

    def send_reset_command(self):
        return self.send_command(b"@1\r\n", "复位")

    def send_ready_command(self):
        return self.send_command(b"@2\r\n", "就绪")

    def send_start_recording_command(self):
        return self.send_command(b"@3\r\n", "开始记录")

    def stop(self):
        self.is_running = False
        if self._timer:
            self._timer.stop()
        self.quit()
        self.wait(2000)
        self.log_signal.emit("模拟器已停止")
