"""共享的水体物理核心：喝水页水钟与桌面小电脑像素水屏共用同一套状态。

设计纪律：
- 只负责物理状态和数值，不做任何 Qt 绘制，方便两种视觉语言复用；
- 跟手倾斜由当前拖动速度直接决定，残余晃动只在速度突变时注入；
- 剧烈甩动会抛出水团：上升 → 贴顶停留 → 滑落，全程可在小屏上看清。

坐标/单位：
- 输入的 ax/ay 是相邻帧的窗口位移（像素），不是加速度；
- tilt 为弧度，slosh 为像素量，droplet.p 为 0..1 行程。
"""

from __future__ import annotations

import math


class WaterPhysics:
    """圆瓶水体物理：跟手倾斜 + 残余晃动 + 甩顶水团。"""

    TILT_LIMIT = 1.48
    TILT_MAP = 0.060
    SLOPE_LIMIT = 20.0

    def __init__(self) -> None:
        self.t = 0.0
        self.tilt = 0.0
        self.tilt_target = 0.0
        self.drag_vx = 0.0
        self.drag_last_vx = 0.0
        self.slosh = 0.0
        self.slosh_vel = 0.0
        # 甩顶水团
        self.droplet_active = False
        self.droplet_p = 0.0
        self.droplet_v = 0.0
        self.droplet_side = 1
        self.droplet_phase = "idle"   # idle / rise / stick / fall
        self.droplet_hold = 0.0

    # ---- 输入 ---------------------------------------------------------
    def on_drag_motion(self, ax: float, ay: float) -> None:
        vx = max(-95.0, min(95.0, float(ax)))
        vy = max(-60.0, min(60.0, float(ay)))
        self.drag_vx = self.drag_vx * 0.25 + vx * 0.75
        self.tilt_target = max(
            -self.TILT_LIMIT,
            min(self.TILT_LIMIT, -self.drag_vx * self.TILT_MAP),
        )
        dv = self.drag_vx - self.drag_last_vx
        self.slosh_vel += max(-30.0, min(30.0, dv)) * 0.70
        self.slosh_vel += vy * 0.35
        if abs(vx) > 12.0 and not self.droplet_active:
            self.droplet_active = True
            self.droplet_p = 0.0
            self.droplet_v = 0.014 + min(0.008, abs(vx) * 0.00018)
            self.droplet_side = 1 if vx > 0 else -1
            self.droplet_phase = "rise"
            self.droplet_hold = 0.0
        self.drag_last_vx = self.drag_vx

    def on_drag_stop(self) -> None:
        self.drag_vx = 0.0
        self.drag_last_vx = 0.0
        self.tilt_target = 0.0

    def splash(self) -> None:
        """记录成功时的涟漪由调用方自行处理，这里只加一点轻微晃动。"""
        self.slosh_vel += 2.5

    # ---- 积分 ---------------------------------------------------------
    def step(self, dt: float = 0.04) -> None:
        self.t += dt
        self.drag_vx *= 0.72
        if abs(self.drag_vx) < 0.05:
            self.drag_vx = 0.0
        self.tilt_target = max(
            -self.TILT_LIMIT,
            min(self.TILT_LIMIT, -self.drag_vx * self.TILT_MAP),
        )
        self.tilt += (self.tilt_target - self.tilt) * 0.55

        k_slosh, c_slosh = 0.085, 0.91
        self.slosh_vel = (self.slosh_vel - k_slosh * self.slosh) * c_slosh
        self.slosh += self.slosh_vel
        self.slosh = max(-20.0, min(20.0, self.slosh))

        if self.droplet_active:
            if self.droplet_phase == "rise":
                self.droplet_p += self.droplet_v
                self.droplet_v -= 0.00035
                if self.droplet_p >= 1.0:
                    self.droplet_p = 1.0
                    self.droplet_phase = "stick"
                    self.droplet_hold = 0.30
            elif self.droplet_phase == "stick":
                self.droplet_hold -= 0.04
                if self.droplet_hold <= 0.0:
                    self.droplet_phase = "fall"
                    self.droplet_v = -0.008
            else:
                self.droplet_p += self.droplet_v
                self.droplet_v -= 0.0005
                if self.droplet_p <= 0.0:
                    self.droplet_active = False
                    self.droplet_phase = "idle"

        if (abs(self.tilt) < 0.0004 and abs(self.tilt_target) < 0.0004
                and abs(self.slosh) < 0.05 and abs(self.slosh_vel) < 0.05):
            self.tilt = self.tilt_target = self.slosh = self.slosh_vel = 0.0

    def is_idle(self) -> bool:
        return (not self.droplet_active
                and abs(self.tilt) < 0.0004 and abs(self.tilt_target) < 0.0004
                and abs(self.slosh) < 0.05 and abs(self.slosh_vel) < 0.05)

    # ---- 供绘制层使用的派生量 -----------------------------------------
    def slope(self) -> float:
        """水面切线斜率：接近 90° 时形成竖直水墙，不会 tan 发散。"""
        tilt = max(-1.52, min(1.52, self.tilt))
        s = math.sin(tilt) / max(0.05, math.cos(tilt))
        return max(-self.SLOPE_LIMIT, min(self.SLOPE_LIMIT, s))

    def surface_y(self, x: float, cx: float, rest_top: float, width: float,
                  left: float, wave_amp_base: float = 2.4) -> float:
        """给定横坐标，返回水面 y（含驻波）。绘制层按自己的尺寸传入几何量。"""
        slope = self.slope()
        phase = (x - left) / max(1.0, width) * math.tau
        y = rest_top + slope * (x - cx)
        y += math.sin(phase * 2 + self.t * 1.6) * (wave_amp_base + abs(self.slosh) * 0.35)
        y += math.sin(phase * 3.4 - self.t * 1.05) * (1.4 + abs(self.slosh) * 0.18)
        y += math.sin(phase * 1.2 - self.t * 4.0) * self.slosh * 0.30
        return y

    def ceiling_strength(self) -> float:
        """贴顶水膜强度 0..1：倾角超过 0.95rad 才出现。"""
        return max(0.0, min(1.0, (abs(self.tilt) - 0.95) / (self.TILT_LIMIT - 0.95)))

    def splash_strength(self) -> float:
        return min(1.0, max(abs(self.tilt) / self.TILT_LIMIT, abs(self.slosh) / 20.0))
