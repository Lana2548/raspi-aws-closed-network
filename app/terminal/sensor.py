"""設備の温度を読む。

本書ではセンサーを付けず、Pi の CPU 温度を設備の温度に見立てる。
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Callable

# Linux が CPU 温度を「千分の一度」の整数で出しているファイル。
THERMAL_ZONE = Path("/sys/class/thermal/thermal_zone0/temp")


def read_temperature(path: Path = THERMAL_ZONE) -> float | None:
    """温度を摂氏で返す。小数第1位に丸める。読めないときは None を返す。"""
    try:
        return round(int(path.read_text().strip()) / 1000, 1)
    except (OSError, ValueError):
        return None


def simulated_temperature(clock: Callable[[], float] = time.time) -> float:
    """Pi 以外の PC で画面を確かめるための、ゆっくり上下する仮の温度。"""
    return round(45 + 5 * math.sin(clock() / 30), 1)
