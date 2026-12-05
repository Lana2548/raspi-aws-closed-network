"""設定ファイル（TOML）の読み込み。"""

from __future__ import annotations

import tomllib
from pathlib import Path


class ConfigError(Exception):
    """設定ファイルはあるが、読めなかった。"""


def load(path: Path) -> dict:
    """設定ファイルを読んで辞書で返す。

    ファイルが無いときは空の設定を返す。設定が無くても画面アプリは起動でき、
    ランプはすべて消えた状態になる。
    """
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return {}
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path.name} の書式が正しくありません（{e}）") from e
    except OSError as e:
        raise ConfigError(f"{path.name} を開けません（{e.strerror}）") from e
