"""「名前解決」のランプの確かめ方。決めた名前を引き、返ったアドレスが決めた範囲に入っているかを見る。

名前は、アプリが通信するときと同じ、OS の名前解決で引く。Pi では、/etc/resolv.conf に書かれた
DNS サーバーに尋ねることになる。S3 の標準のホスト名を引いて、VPC の中のアドレスが返れば、
工場からの問い合わせが AWS へ転送されている。
"""

from __future__ import annotations

import ipaddress
import queue
import re
import socket
import threading
from typing import Callable

from . import lamps

# 名前を受け取り、返った IPv4 アドレスの一覧を返す関数。引けなかったときは OSError を送出する。
Resolve = Callable[[str], list[str]]

# 名前を引くのを待つ上限（秒）。確認は1つのスレッドで順に行うので、
# ここで待つあいだ、ほかのランプの確認も止まる。
LOOKUP_TIMEOUT_SECONDS = 3.0

# 設定の値をそのまま名前解決に渡さない。ドットで区切った名前の形に合うものだけを使う。
# 最後の区切りは英字だけにしている。IP アドレスを書くと、DNS サーバーに尋ねないまま
# そのアドレスが返り、名前を引けたことにならないため。
_NAME = re.compile(r"(?=.{1,253}\Z)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")

# 画面の下に出すアドレスの数。正常なときは、エンドポイントの2つが収まる。
# 異常なときは、何が返ったかが分かればよいので、1つにする。
_SHOWN_WHEN_OK = 2
_SHOWN_WHEN_NG = 1


def _lookup(name: str) -> list[str]:
    """name を OS の名前解決で引き、返った IPv4 アドレスを、返った順に重複なく並べる。"""
    # AF_INET は、IPv4 アドレスだけを求める指定。
    # SOCK_STREAM を付けないと、同じアドレスが通信の種類の数だけ並んで返る。
    infos = socket.getaddrinfo(name, None, family=socket.AF_INET, type=socket.SOCK_STREAM)
    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)
    return addresses


def resolve_with_os(name: str, timeout: float = LOOKUP_TIMEOUT_SECONDS) -> list[str]:
    """name を OS の名前解決で引く。timeout 秒待っても終わらなければ、TimeoutError を送出する。

    getaddrinfo には、待つ時間の上限を渡せない。DNS サーバーから応答がないと、OS の設定で決まる
    時間（Linux の既定では、5秒を2回）戻らない。そこで、別のスレッドで引き、こちらは timeout 秒で
    待つのをやめる。引いているスレッドは、OS が諦めた時点で終わる。
    """
    outcome: queue.Queue = queue.Queue(maxsize=1)

    def work() -> None:
        try:
            outcome.put(_lookup(name))
        except Exception as e:  # noqa: BLE001
            # 例外は、待っている側で送出し直す。
            outcome.put(e)

    # daemon=True は、画面アプリを止めるときに、このスレッドの終わりを待たない指定。
    threading.Thread(target=work, name="dns-lookup", daemon=True).start()

    try:
        result = outcome.get(timeout=timeout)
    except queue.Empty:
        raise TimeoutError(f"{timeout:g}秒待っても応答がありません") from None
    if isinstance(result, Exception):
        raise result
    return result


def explain_failure(error: OSError) -> str:
    """名前を引けなかった理由を、画面に出す短い文にする。"""
    if isinstance(error, socket.gaierror):
        if error.errno == socket.EAI_NONAME:
            return "その名前が見つかりません"
        if error.errno == socket.EAI_AGAIN:
            return "DNS サーバーから答えが得られません"
    return error.strerror or str(error)


def _listing(addresses: list[str], shown: int) -> str:
    """アドレスを shown 個まで並べる。それより多いときは、続きがあることを示す。"""
    text = "、".join(addresses[:shown])
    return f"{text} など" if len(addresses) > shown else text


def check(section: dict, config: dict, resolve: Resolve = resolve_with_os) -> lamps.Result:
    """決めた名前を引くと、決めた範囲（VPC の中）のアドレスだけが返るか。"""
    name = section.get("name")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        return lamps.Result(lamps.NG, "name に、引く名前を s3.ap-northeast-1.amazonaws.com の形で書いてください")

    expect = section.get("expect")
    try:
        if not isinstance(expect, str):
            raise ValueError(expect)
        network = ipaddress.IPv4Network(expect)
    except ValueError:
        return lamps.Result(lamps.NG, "expect に、返るはずのアドレスの範囲を 10.20.0.0/24 の形で書いてください")

    try:
        addresses = resolve(name)
    except OSError as e:
        return lamps.Result(lamps.NG, f"{name} を引けません（{explain_failure(e)}）")

    if not addresses:
        return lamps.Result(lamps.NG, f"{name} を引いても、IPv4 アドレスが返りません")

    outside = [address for address in addresses if ipaddress.IPv4Address(address) not in network]
    if outside:
        # インターネットで使われるアドレスなら、公開の DNS の答えがそのまま返っている。
        if all(ipaddress.IPv4Address(address).is_global for address in outside):
            kind = "公開のアドレス"
        else:
            kind = f"{network} の外のアドレス"
        return lamps.Result(lamps.NG, f"{name} を引くと、{kind}（{_listing(outside, _SHOWN_WHEN_NG)}）が返ります")

    return lamps.Result(lamps.OK, f"{name} を引くと、{_listing(addresses, _SHOWN_WHEN_OK)} が返ります")
