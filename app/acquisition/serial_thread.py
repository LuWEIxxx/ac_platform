"""串口采集线程：从 mian4.py 重构移植。

- 帧格式：RxxxxPxxxxxLxxxx（电阻4位/重量5位前4整后1小/距离4位）
- 温湿度帧：HxxxxTxxxx（下位机在开始记录后一次性发送）
- 指令：@1 清零/复位（保持 mian4.py 一致）、@2 就绪、@3 开始记录
- 形变修正已取消（deformation=0，offset 769）——密度/电导率列仅供审计
"""
from __future__ import annotations

import re

try:
    import serial
    import serial.tools.list_ports
except ImportError:          # 允许无 pyserial 环境下导入本模块做纯逻辑测试
    serial = None

from PyQt5.QtCore import QThread, pyqtSignal

DATA_PATTERN = re.compile(r"R(\d{4})P(\d{5})L(\d{4})")
ENV_PATTERN = re.compile(r"H(\d{4})T(\d{4})")


def parse_frames(buffer: str):
    """从缓冲区循环解析数据帧和温湿度帧。返回 (events, rest_buffer)。

    events: [("data", resistance, weight, distance) | ("env", humidity, temperature)]
    """
    events = []
    while True:
        match = DATA_PATTERN.search(buffer)
        if match:
            resistance = int(match.group(1))
            weight = int(match.group(2)[:4]) + int(match.group(2)[4]) / 10.0
            distance = int(match.group(3))
            events.append(("data", resistance, weight, distance))
            buffer = buffer[match.end():]
            continue
        match = ENV_PATTERN.search(buffer)
        if match:
            events.append(("env", int(match.group(1)), int(match.group(2))))
            buffer = buffer[match.end():]
            continue
        break
    return events, buffer


class SerialThread(QThread):
    data_signal = pyqtSignal(int, float, int)   # 电阻、重量、距离
    env_signal = pyqtSignal(int, int)           # 湿度、温度
    log_signal = pyqtSignal(str)

    def __init__(self, port: str, baudrate: int = 9600):
        super().__init__()
        self.port = port
        self.baudrate = baudrate
        self.ser = None
        self.is_running = False

    def run(self):
        if serial is None:
            self.log_signal.emit("错误：pyserial 未安装")
            return
        try:
            self.ser = serial.Serial(
                port=self.port, baudrate=self.baudrate, timeout=0.1,
                bytesize=8, parity="N", stopbits=1,
            )
            self.is_running = True
            self.log_signal.emit(f"成功打开串口：{self.port} (波特率{self.baudrate})")
            buffer = ""
            while self.is_running:
                if self.ser.in_waiting > 0:
                    data = self.ser.read(self.ser.in_waiting).decode("utf-8", errors="ignore")
                    buffer += data
                    events, buffer = parse_frames(buffer)
                    for event in events:
                        if event[0] == "data":
                            self.data_signal.emit(event[1], event[2], event[3])
                        else:
                            self.env_signal.emit(event[1], event[2])
        except Exception as exc:  # noqa: BLE001
            self.log_signal.emit(f"串口错误：{exc}")
        finally:
            if self.ser and self.ser.is_open:
                self.ser.close()
            self.is_running = False
            self.log_signal.emit(f"串口{self.port}已关闭")

    def send_command(self, packet: bytes, label: str) -> bool:
        if not (self.is_running and self.ser and self.ser.is_open):
            self.log_signal.emit(f"错误：串口未打开，无法发送{label}指令")
            return False
        try:
            self.ser.write(packet)
            self.log_signal.emit(f"已发送{label}指令：{packet.decode('utf-8').strip()}")
            return True
        except Exception as exc:  # noqa: BLE001
            self.log_signal.emit(f"发送{label}指令失败：{exc}")
            return False

    # 指令封装（@1 清零/复位保持与 mian4.py 一致）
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
        self.wait()


def list_serial_ports() -> list[str]:
    if serial is None:
        return []
    return [port.device for port in serial.tools.list_ports.comports()]


def auto_detect_ch340() -> str | None:
    if serial is None:
        return None
    for port in serial.tools.list_ports.comports():
        if "CH340" in port.description or "CH340" in port.hwid:
            return port.device
    return None
