"""ランプごとの確かめ方。章が進むたびに、ここに関数を足す。"""

from __future__ import annotations

import ipaddress
import subprocess
from typing import Callable

from . import lamps

# アドレスを受け取り、応答があったかを返す関数。
Ping = Callable[[str], bool]


def ping_once(address: str) -> bool:
    """address に ping を1回送り、応答があったかを返す。"""
    # -c 1 は1回だけ送る指定、-W 1 は応答を1秒だけ待つ指定。
    # ping は、応答が1つも無いと 1 で終わる。
    result = subprocess.run(
        ["ping", "-c", "1", "-W", "1", address],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )
    return result.returncode == 0


def tunnel(section: dict, ping: Ping = ping_once) -> lamps.Result:
    """トンネルの向こう側（AWS の側の、トンネルの内側のアドレス）から応答が返るか。

    トンネルは2本ある。1本でも応答があれば通信は続けられるので、正常とする。
    """
    peers = section.get("peers")
    if not isinstance(peers, list) or not peers:
        return lamps.Result(lamps.NG, "peers に、確かめる相手のアドレスを書いてください")

    # 設定の値をそのままコマンドに渡さない。IP アドレスとして読めるものだけを使う。
    addresses = []
    for peer in peers:
        try:
            if not isinstance(peer, str):
                raise ValueError(peer)
            addresses.append(str(ipaddress.ip_address(peer)))
        except ValueError:
            return lamps.Result(lamps.NG, f"peers に IP アドレスでない値があります（{peer}）")

    total = len(addresses)
    alive = sum(1 for address in addresses if ping(address))
    if alive == 0:
        return lamps.Result(lamps.NG, f"{total}本のうち、応答があるものはありません")
    return lamps.Result(lamps.OK, f"{total}本のうち{alive}本から応答があります")


# ランプの key から、状態を確かめる関数への対応。
CHECKS: dict[str, lamps.Check] = {
    "tunnel": tunnel,
}
