"""画面アプリの起動。

    python3 -m terminal --config terminal.toml
"""

from __future__ import annotations

import argparse
import signal
import threading
from pathlib import Path

from . import sensor
from .monitor import Monitor
from .server import make_server


def main() -> None:
    parser = argparse.ArgumentParser(prog="terminal", description="現場端末の画面アプリ")
    parser.add_argument("--config", type=Path, default=Path("terminal.toml"), help="設定ファイル")
    parser.add_argument("--host", default="127.0.0.1", help="待ち受けるアドレス")
    parser.add_argument("--port", type=int, default=8080, help="待ち受けるポート")
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="Pi 以外の PC で試すとき用。仮の温度を表示する",
    )
    args = parser.parse_args()

    read_temperature = sensor.simulated_temperature if args.simulate else sensor.read_temperature
    monitor = Monitor(args.config, read_temperature)

    try:
        server = make_server(args.host, args.port, monitor)
    except OSError as e:
        # いちばん多いのは、先に起動した画面アプリが同じポートを使っている場合。
        raise SystemExit(
            f"{args.host}:{args.port} で待ち受けられません（{e.strerror}）。"
            "先に起動した画面アプリが動いていないか確かめてください。"
        ) from e

    stop = threading.Event()
    threading.Thread(target=monitor.run_forever, args=(stop,), daemon=True).start()

    # systemd は停止のとき SIGTERM を送る。Ctrl+C と同じ経路で終わらせる。
    def handle_sigterm(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, handle_sigterm)

    print(f"画面アプリを起動しました: http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
