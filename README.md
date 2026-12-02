# 活性炭数据采集、处理分析与预测一体化平台

在既有 PyQt 采集前端（Ac_experiment_QT / mian4.py）基础上，按工作区方法学文档实现完整的
「采集 → 两阶段清洗 → 单曲线多特征指纹 → 重复实验汇总 → 质量门控 → 阶段性碘值预测 → 可视化」一体化程序。

## 环境

独立虚拟环境（**不在项目目录内**）：

```
C:\Users\Wei\.venvs\ac_platform
```

> **为什么放在这里**：Windows 版 PyQt5/Qt5 无法从含中文的路径加载 Qt 插件，
> 虚拟环境若建在 `活性炭项目前端验收` 这类中文目录下，`QApplication` 会直接崩溃（退出码 127）。
> 因此环境固定在纯英文路径 `C:\Users\Wei\.venvs\ac_platform`。

重建环境：

```bash
py -3.13 -m venv C:\Users\Wei\.venvs\ac_platform
C:\Users\Wei\.venvs\ac_platform\Scripts\python.exe -m pip install -r requirements.txt
```

依赖：PyQt5 / pyserial / numpy / pyqtgraph / matplotlib（+ pytest 仅测试用）。
版本已固定在 `requirements.txt`（Python 3.13.9 上验证通过）。

## 运行

```bash
cd ac_platform
C:\Users\Wei\.venvs\ac_platform\Scripts\python.exe main.py        # 启动 GUI
C:\Users\Wei\.venvs\ac_platform\Scripts\python.exe -m pytest tests/ -q   # 单测 + golden 回归
```

在 VSCode 中打开本目录（或上一级工作区）后直接按 `F5`，选「ac_platform: 启动 GUI (main.py)」即可；
解释器已在 `.vscode/settings.json` 中指向上述 venv。

## 目录结构

```
ac_platform/
├── main.py                         # 入口
├── config/active_carbon_methodology_config.json   # 唯一参数来源
├── app/
│   ├── config.py                   # AppConfig：所有阈值/几何/预测参数从 JSON 读取
│   ├── acquisition/
│   │   ├── serial_thread.py        # 串口线程（R/P/L 帧、H/T 帧、@1/@2/@3 指令）
│   │   ├── recorder.py             # 原始 CSV(GBK) + run_meta.json（deformation=0）
│   │   └── simulator.py            # CSV 回放模拟器（无硬件联调）
│   ├── core/                       # 分析引擎（纯 Python，无 UI 依赖）
│   │   ├── loader.py               # CSV 多格式自适应加载（原始/拼音/英文/3列）
│   │   ├── cleaning.py             # 前向段→回落→8500g→尖峰→重算→3sigma→平滑
│   │   ├── features.py             # rho_20/50/80、v_20_80、k_eff、平台、sigma_at_density
│   │   ├── audit.py                # valid/warning/invalid 三档门控
│   │   ├── grouping.py             # 组汇总 + 30g 质量校正（线性/幂，支持预配置）
│   │   ├── prediction.py           # provisional-rho50-ols-v1 + 适用域 + 不确定度
│   │   ├── provenance.py           # SHA-256 / 版本 / 配置哈希
│   │   └── pipeline.py             # analyze_csv / analyze_points 门面
│   └── ui/                         # PyQt5 四选项卡
│       ├── main_window.py
│       ├── tab_acquisition.py      # 元数据表单 + 实时仪表 + 实时曲线(8500/9000g 线)
│       ├── tab_analysis.py         # 清洗审计 + 指纹 + 三曲线视图
│       ├── tab_group.py            # 批量导入 + 组汇总 + outlier + 质量校正
│       ├── tab_prediction.py       # research_screening 声明 + 适用域
│       └── widgets/plot_canvas.py  # matplotlib 嵌入画布
└── tests/
    ├── test_acceptance.py         # 文档第 17 节 10 条验收单测
    └── regression/test_golden_regression.py   # 与 golden JSON 浮点级回归
```

## 关键口径对齐（已用 golden 基准验证）

- 形变修正关闭（deformation=0，offset 769）
- 密度/电导率一律重算，不用 CSV 自带值
- 滑动平均边缘缩短窗口（3/4 点），不补零
- 平台 = 末尾 ceil(20%) 中位数
- 阈值密度取首次向上穿越 + 线性插值，找不到返回 None 不用最近点
- v_20_80 仅在 rho_80 > rho_20 时计算，不截断
- k_eff = 0.05-0.15 MPa 内 ≥10 点 OLS 含截距
- 目标密度超范围返回 None 不外推
- 预测区间宽（常覆盖 800-1100）是真实反映，不隐藏

回归测试结果：cleaned_baseline 50 文件 + recheck 3 文件 + 质量校正模型 + 组汇总
均与 golden 浮点级一致（容差 1e-9，recheck 因数据源为已平滑产物用 precomputed_is_final 模式同样 1e-9 级）。

## 预测结果语义

预测结果统一标记为 `research_screening` / `confidence=low`，附「不替代标准碘值检测」声明。
材料域/粒径/质量范围/rho_50 标定域任一不满足返回 `out_of_domain`，只展示导电响应指纹不显示数值。
