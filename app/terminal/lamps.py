"""画面に並べる5つのランプと、その状態の求め方。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

OFF = "off"  # まだ設定していない
OK = "ok"  # 確かめて、正常だった
NG = "ng"  # 確かめて、異常だった


@dataclass(frozen=True)
class Result:
    state: str
    detail: str
    # 状態のほかに、画面へ渡したい値。例: API から受け取った設備の名前。
    facts: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Lamp:
    key: str  # 設定ファイルのセクション名
    label: str  # 画面に出す名前


# 並び順は、本の章で点いていく順番と同じ。
LAMPS = (
    Lamp("tunnel", "トンネル"),
    Lamp("route", "経路"),
    Lamp("s3", "S3"),
    Lamp("dns", "名前解決"),
    Lamp("api", "API"),
)

# 設定ファイルのうちそのランプのセクションと、設定の全体を受け取り、ランプの状態を返す関数。
# 実物は checks.py にある。
Check = Callable[[dict, dict], Result]


def evaluate(config: dict, checks: dict[str, Check]) -> list[dict]:
    """設定に書かれたランプだけを確かめ、5つ分の状態を並び順どおりに返す。

    checks は、ランプの key から、状態を確かめる関数への対応。
    """
    return [
        {"key": lamp.key, "label": lamp.label, **_evaluate_one(lamp, config, checks).__dict__}
        for lamp in LAMPS
    ]


def _evaluate_one(lamp: Lamp, config: dict, checks: dict[str, Check]) -> Result:
    section = config.get(lamp.key)
    if section is None:
        return Result(OFF, "未設定")

    check = checks.get(lamp.key)
    if check is None:
        return Result(OFF, "この版の画面アプリでは確かめられません")

    # 確認の途中で例外が出ても、画面アプリ全体は止めない。異常として画面に出す。
    try:
        return check(section, config)
    except Exception as e:  # noqa: BLE001
        return Result(NG, f"確認中にエラーが出ました（{e}）")
