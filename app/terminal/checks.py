"""ランプごとの確かめ方。

「トンネル」と「経路」はこのファイルに、ほかのランプは check_<名前>.py にある。
画面アプリが使う対応表（CHECKS）は、このファイルの末尾にまとめている。
"""

from __future__ import annotations

import ipaddress
import json
import subprocess
from typing import Callable

from . import check_api, check_dns, check_s3, lamps

# アドレスを受け取り、応答があったかを返す関数。
Ping = Callable[[str], bool]

# 宛先の範囲を受け取り、その範囲ちょうどの経路を、ip コマンドの JSON の形で返す関数。
ShowRoute = Callable[[str], list[dict]]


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


def tunnel(section: dict, config: dict, ping: Ping = ping_once) -> lamps.Result:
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


def show_route(destination: str) -> list[dict]:
    """Pi の経路表から、destination ちょうどの範囲への経路を取り出す。"""
    # 範囲だけを書くと、ip はその範囲ちょうどの経路だけを選ぶ（より広い範囲の経路は選ばない）。
    result = subprocess.run(
        ["ip", "-json", "route", "show", destination],
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    return json.loads(result.stdout or "[]")


def route(section: dict, config: dict, show: ShowRoute = show_route) -> lamps.Result:
    """相手のネットワークへの経路を、BGP で受け取って経路表に入れているか。"""
    destination = section.get("destination")
    try:
        if not isinstance(destination, str):
            raise ValueError(destination)
        network = str(ipaddress.ip_network(destination))
    except ValueError:
        return lamps.Result(lamps.NG, "destination に、相手のネットワークの範囲を 10.20.0.0/24 の形で書いてください")

    routes = show(network)
    learned = [entry for entry in routes if entry.get("protocol") == "bgp"]
    if not learned:
        if routes:
            return lamps.Result(lamps.NG, f"{network} への経路はありますが、BGP で受け取ったものではありません")
        return lamps.Result(lamps.NG, f"{network} への経路がありません")

    # 送り先が1つのときは経路そのものに、複数のときは nexthops の中に、出ていくインターフェイスが入る。
    devices: list[str] = []
    for entry in learned:
        for hop in entry.get("nexthops") or [entry]:
            device = hop.get("dev")
            if device and device not in devices:
                devices.append(device)
    via = "、".join(devices) if devices else "インターフェイス不明"
    return lamps.Result(lamps.OK, f"{network} への経路があります（{via} 経由）")


# ランプの key から、状態を確かめる関数への対応。
CHECKS: dict[str, lamps.Check] = {
    "tunnel": tunnel,
    "route": route,
    "s3": check_s3.check,
    "dns": check_dns.check,
    "api": check_api.check,
}
