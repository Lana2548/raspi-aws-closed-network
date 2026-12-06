"""画面に出す状態をまとめて持つ。"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable

from . import checks
from . import config as config_module
from . import lamps

DEFAULT_EQUIPMENT_ID = "未設定"

# 1回の確認にかかりうる時間の目安（秒）。相手に届かないあいだは、ランプごとに時間切れまで待つ。
# S3 の送信（15秒）、API（4秒）、名前解決（3秒）、ping（2秒）を足すと 24秒になる。
# これより短い時間で「確認が止まった」と判定すると、故障を調べている最中に、
# 画面の表示が「ランプの確認が止まっています」に切り替わってしまう。
SLOWEST_CHECK_SECONDS = 30.0


class Monitor:
    """ランプの状態を一定間隔で確かめ直し、最新の結果を返す。

    ランプの確認は通信を伴い、時間がかかることがある。画面からの問い合わせを
    待たせないよう、確認は別スレッドで行い、問い合わせには直近の結果を返す。
    温度だけは読むのが速いので、問い合わせのたびに読む。
    """

    def __init__(
        self,
        config_path: Path,
        read_temperature: Callable[[], float | None],
        interval: float = 5.0,
        clock: Callable[[], float] = time.time,
        checks_by_lamp: dict[str, lamps.Check] | None = None,
    ) -> None:
        self._config_path = config_path
        self._read_temperature = read_temperature
        self._interval = interval
        self._clock = clock
        self._checks = checks.CHECKS if checks_by_lamp is None else checks_by_lamp
        self._lock = threading.Lock()
        self._config: dict = {}
        self._error: str | None = None
        self._lamps: list[dict] = lamps.evaluate({}, self._checks)
        self._checked_at: float | None = None

    def refresh(self) -> None:
        """設定を読み直し、ランプを確かめ直す。"""
        # 設定は毎回読み直す。ファイルを保存すれば、再起動なしで画面に反映される。
        # 読めなかったときは直前の設定で動かし続け、理由だけを画面に出す。
        try:
            config = config_module.load(self._config_path)
            error = None
        except config_module.ConfigError as e:
            config = self._config
            error = str(e)

        result = lamps.evaluate(config, self._checks)

        with self._lock:
            self._config = config
            self._error = error
            self._lamps = result
            self._checked_at = self._clock()

    def snapshot(self) -> dict:
        """画面に渡す、いまの状態。"""
        with self._lock:
            terminal = self._config.get("terminal", {})
            return {
                "equipment_id": terminal.get("equipment_id", DEFAULT_EQUIPMENT_ID),
                "equipment_name": self._fact("api", "equipment_name"),
                "temperature_c": self._read_temperature(),
                "lamps": [dict(lamp) for lamp in self._lamps],
                "checked_at": self._checked_at,
                "stale": self._is_stale(),
                "config_error": self._error,
            }

    def _fact(self, lamp_key: str, name: str):
        """ランプの確認で分かった値を取り出す。まだ分かっていなければ None。"""
        for lamp in self._lamps:
            if lamp["key"] == lamp_key:
                return lamp.get("facts", {}).get(name)
        return None

    def _is_stale(self) -> bool:
        """ランプの確認が止まっていて、表示が古いかどうか。"""
        if self._checked_at is None:
            return False
        return self._clock() - self._checked_at > self._interval * 3 + SLOWEST_CHECK_SECONDS

    def run_forever(self, stop: threading.Event) -> None:
        while not stop.is_set():
            # ここで例外を逃がすとスレッドが終わり、画面は古い状態を出し続ける。
            # 理由を画面に出して、次の回でやり直す。
            try:
                self.refresh()
            except Exception as e:  # noqa: BLE001
                with self._lock:
                    self._error = f"ランプの確認中にエラーが出ました（{e}）"
            stop.wait(self._interval)
