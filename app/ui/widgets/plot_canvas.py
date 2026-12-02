"""matplotlib 嵌入 Qt 的画布，供静态分析图使用。"""
from __future__ import annotations

import matplotlib
matplotlib.use("Qt5Agg")
# Windows 中文字体配置（修复图例/坐标名中文显示成方块的问题）
matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
matplotlib.rcParams["axes.unicode_minus"] = False     # 负号正常显示
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402


class PlotCanvas(FigureCanvasQTAgg):
    def __init__(self, parent=None, width=7, height=4, dpi=100):
        self.fig = Figure(figsize=(width, height), dpi=dpi, tight_layout=True)
        super().__init__(self.fig)
        self.setParent(parent)
        self.ax = self.fig.add_subplot(111)

    def clear(self):
        self.fig.clear()
        self.ax = self.fig.add_subplot(111)
        self.draw_idle()

    def plot_density_conductivity(self, cleaned, raw=None, rejected=None,
                                  crossing_points=None, title="密度-电导率曲线"):
        """密度-电导率曲线，可选叠加原始/剔除点与穿越点标注。"""
        self.fig.clear()
        self.ax = self.fig.add_subplot(111)
        ax = self.ax
        if raw is not None:
            ax.scatter([r[0] for r in raw], [r[1] for r in raw],
                       s=6, color="#cccccc", label="原始点", zorder=1)
        if rejected:
            ax.scatter([r[0] for r in rejected], [r[1] for r in rejected],
                       s=14, color="#e24b4a", marker="x", label="剔除点", zorder=2)
        if cleaned:
            ax.plot([p["density"] for p in cleaned],
                    [p["conductivity"] for p in cleaned],
                    color="#185fa5", lw=1.5, label="保留(平滑)", zorder=3)
        if crossing_points:
            for label, pt in crossing_points.items():
                if pt is not None:
                    ax.axvline(pt, color="#ba7517", ls="--", lw=0.8, alpha=0.7)
                    ax.text(pt, ax.get_ylim()[0], f" {label}", color="#854f0b", fontsize=8, va="bottom")
        ax.set_xlabel("密度 (g/cm³)")
        ax.set_ylabel("电导率")
        ax.set_title(title)
        if ax.get_lines() or ax.collections:
            ax.legend(loc="best", fontsize=8)
        self.draw_idle()

    def plot_normalized(self, normalized, title="相对密度-归一化电导率"):
        """归一化曲线 + 20/50/80% 阈值线。"""
        self.fig.clear()
        self.ax = self.fig.add_subplot(111)
        ax = self.ax
        rho = [p["rho_relative"] for p in normalized]
        sigma = [p["sigma_normalized"] for p in normalized]
        ax.plot(rho, sigma, color="#0f6e56", lw=1.5, label="归一化曲线")
        for t, color in [(0.2, "#e24b4a"), (0.5, "#ba7517"), (0.8, "#185fa5")]:
            ax.axhline(t, color=color, ls="--", lw=0.7, alpha=0.6, label=f"{int(t*100)}%阈值")
            ax.text(0.02, t, f"{int(t*100)}%", color=color, fontsize=8, va="bottom")
        ax.set_xlabel("相对密度位置")
        ax.set_ylabel("归一化电导率")
        ax.set_title(title)
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1.05)
        ax.legend(loc="best", fontsize=8)
        self.draw_idle()

    def plot_keff_segment(self, cleaned, metrics, cfg):
        """k_eff 有效压力区间拟合段。"""
        self.fig.clear()
        self.ax = self.fig.add_subplot(111)
        ax = self.ax
        pmin, pmax = cfg.features.effective_pressure_mpa
        xs, ys = [], []
        seg_x, seg_y = [], []
        for p in cleaned:
            pres = cfg.geometry.pressure_mpa(p["weight_g"])
            xs.append(p["density"])
            ys.append(p["conductivity"])
            if pmin <= pres <= pmax:
                seg_x.append(p["density"])
                seg_y.append(p["conductivity"])
        ax.scatter(xs, ys, s=6, color="#cccccc", label="全部平滑点", zorder=1)
        if seg_x:
            ax.scatter(seg_x, seg_y, s=14, color="#0f6e56", label="0.05-0.15MPa 区间", zorder=2)
        if metrics.get("k_eff") is not None and seg_x:
            x0, x1 = min(seg_x), max(seg_x)
            k = metrics["k_eff"]
            import statistics
            ybar = statistics.fmean(seg_y)
            xbar = statistics.fmean(seg_x)
            b = ybar - k * xbar
            ax.plot([x0, x1], [k * x0 + b, k * x1 + b], color="#e24b4a", lw=1.5,
                    label=f"k_eff={k:.4e} (R²={metrics.get('k_eff_r2', 0):.3f})")
        ax.set_xlabel("密度 (g/cm³)")
        ax.set_ylabel("电导率")
        ax.set_title("k_eff 有效压力区间拟合")
        ax.legend(loc="best", fontsize=8)
        self.draw_idle()

    def plot_scatter(self, x, y, labels, highlight=None, xlabel="", ylabel="", title=""):
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        for i, (xv, yv, lab) in enumerate(zip(x, y, labels)):
            color = "#e24b4a" if (highlight and lab in highlight) else "#185fa5"
            ax.scatter(xv, yv, color=color, s=40, zorder=2)
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.set_title(title)
        self.draw_idle()
