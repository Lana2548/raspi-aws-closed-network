"""「S3」のランプの確かめ方。設備の温度を、決めた間隔で S3 のバケットへ送る。

画面アプリは Python の標準ライブラリだけで動かすので、送信には AWS CLI（aws コマンド）を呼ぶ。
認証情報は、AWS CLI が ~/.aws/credentials から読む。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone, tzinfo
from typing import Callable

from . import lamps, sensor

# 送り先（s3://バケット/キー）、送る中身、エンドポイントの URL（標準の宛先へ送るなら None）を
# 受け取り、失敗の理由を返す関数。成功したときは None を返す。
Upload = Callable[[str, str, str | None], str | None]

# 送る間隔（秒）。設定の interval_seconds で変えられる。
DEFAULT_INTERVAL_SECONDS = 60
MIN_INTERVAL_SECONDS = 10
MAX_INTERVAL_SECONDS = 86400

# aws コマンドを待つ上限（秒）。確認は1つのスレッドで順に行うので、
# ここで待つあいだ、ほかのランプの確認も止まる。
COMMAND_TIMEOUT_SECONDS = 15

# 設定の値をそのままコマンドに渡さない。次の形に合うものだけを使う。
# バケットの名前。英小文字、数字、ハイフンで、3〜63文字。
_BUCKET = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
# S3 用のインターフェイス型エンドポイントの、バケットへの要求に使う宛先。
_ENDPOINT_URL = re.compile(r"https://bucket\.vpce-[0-9a-z-]+\.s3\.[0-9a-z-]+\.vpce\.amazonaws\.com")
# 設備の ID。オブジェクトのキーの先頭に使う。
_EQUIPMENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")

# AWS CLI が API のエラーを出すときの形。括弧の中がエラーの名前。
_ERROR_CODE = re.compile(r"An error occurred \((\w+)\)")


def explain_failure(stderr: str) -> str:
    """AWS CLI のエラーの文面から、画面に出す短い理由を選ぶ。"""
    text = " ".join(stderr.split())

    if "Unable to locate credentials" in text:
        return "認証情報がありません"
    if "Could not connect to the endpoint URL" in text or "Connect timeout on endpoint URL" in text:
        return "送り先につながりません"
    if "Read timeout on endpoint URL" in text:
        return "応答が時間内に返りません"

    match = _ERROR_CODE.search(text)
    if match:
        code = match.group(1)
        if code == "AccessDenied":
            # S3 は、どの種類のポリシーの判定で拒んだかを、文面に入れて返す。
            if "VPC endpoint policy" in text:
                return "エンドポイントポリシーで拒否されました"
            if "resource-based policy" in text:
                return "バケットポリシーで拒否されました"
            if "identity-based policy" in text:
                return "IAM ポリシーで拒否されました"
            return "AccessDenied で拒否されました"
        if code in ("InvalidAccessKeyId", "SignatureDoesNotMatch"):
            return "アクセスキーが正しくありません"
        if code == "NoSuchBucket":
            return "バケットがありません"
        return f"S3 が {code} のエラーを返しました"

    # 知らない形のエラーは、最後の行をそのまま出す。画面に収まるよう、長さを切る。
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    if lines:
        return f"aws コマンドの出力: {lines[-1][:80]}"
    return "aws コマンドが失敗しました"


def upload_with_aws_cli(destination: str, body: str, endpoint_url: str | None) -> str | None:
    """body を、AWS CLI で destination（s3://バケット/キー）へ送る。"""
    # 送り元の - は、標準入力から読む指定。ファイルを作らずに送れる。
    # --endpoint-url を付けないと、AWS CLI は S3 の標準の宛先へ送る。
    command = ["aws", "s3", "cp", "-", destination, "--only-show-errors"]
    command += ["--cli-connect-timeout", "5", "--cli-read-timeout", "10"]
    if endpoint_url is not None:
        command += ["--endpoint-url", endpoint_url]

    try:
        result = subprocess.run(
            command,
            input=body,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS,
            check=False,
            # AWS CLI は、失敗すると自分でやり直す。そのあいだ、ほかのランプの確認が止まるので、
            # やり直しは次の回に任せる。
            env={**os.environ, "AWS_MAX_ATTEMPTS": "1"},
        )
    except FileNotFoundError:
        return "aws コマンドがありません"
    except subprocess.TimeoutExpired:
        return "aws コマンドが時間内に終わりません"
    except OSError as e:
        return f"aws コマンドを実行できません。{e.strerror}"

    if result.returncode == 0:
        return None
    return explain_failure(result.stderr)


class PeriodicUpload:
    """設備の温度を、決めた間隔で S3 のバケットへ送る。

    ランプの確認は5秒おきに呼ばれる。毎回は送らず、間隔が来ていないときは直前の結果を返す。
    送り先か設備の ID が変わったときは、間隔を待たずに送る。設定を保存すれば、数秒で結果が分かる。

    確認は1つのスレッドから順に呼ばれるので、排他はしていない。
    """

    def __init__(
        self,
        upload: Upload = upload_with_aws_cli,
        read_temperature: Callable[[], float | None] = sensor.read_temperature,
        clock: Callable[[], float] = time.time,
        tz: tzinfo | None = None,
    ) -> None:
        self._upload = upload
        self._read_temperature = read_temperature
        self._clock = clock
        # 画面に出す時刻のタイムゾーン。None なら、Pi に設定されたもの。
        self._tz = tz
        self._last_target: tuple[str, str | None, str] | None = None
        self._last_at = 0.0
        self._last_result: lamps.Result | None = None

    def __call__(self, section: dict, config: dict) -> lamps.Result:
        bucket = section.get("bucket")
        if not isinstance(bucket, str) or not _BUCKET.fullmatch(bucket):
            return lamps.Result(lamps.NG, "bucket に、バケットの名前を raspi-lab-logs-123456789012 の形で書いてください")

        # endpoint_url は省ける。省くと、S3 の標準の宛先へ送る。
        endpoint_url = section.get("endpoint_url")
        if endpoint_url is not None and (not isinstance(endpoint_url, str) or not _ENDPOINT_URL.fullmatch(endpoint_url)):
            return lamps.Result(
                lamps.NG,
                "endpoint_url は https://bucket.vpce-….s3.ap-northeast-1.vpce.amazonaws.com の形で書いてください",
            )

        interval = section.get("interval_seconds", DEFAULT_INTERVAL_SECONDS)
        if (
            isinstance(interval, bool)
            or not isinstance(interval, (int, float))
            or not MIN_INTERVAL_SECONDS <= interval <= MAX_INTERVAL_SECONDS
        ):
            return lamps.Result(
                lamps.NG,
                f"interval_seconds は {MIN_INTERVAL_SECONDS} から {MAX_INTERVAL_SECONDS} までの秒数で書いてください",
            )

        terminal = config.get("terminal")
        equipment_id = terminal.get("equipment_id") if isinstance(terminal, dict) else None
        if not isinstance(equipment_id, str) or not _EQUIPMENT_ID.fullmatch(equipment_id):
            return lamps.Result(lamps.NG, "[terminal] の equipment_id に、設備の ID を press-01 の形で書いてください")

        now = self._clock()
        target = (bucket, endpoint_url, equipment_id)
        # 時計が巻き戻ったとき（差が負になる）は、待たずに送る。
        if self._last_result is not None and target == self._last_target and 0 <= now - self._last_at < interval:
            return self._last_result

        result = self._send(bucket, endpoint_url, equipment_id, now)
        self._last_target = target
        self._last_at = now
        self._last_result = result
        return result

    def _send(self, bucket: str, endpoint_url: str | None, equipment_id: str, now: float) -> lamps.Result:
        # キーと中身の日時は、協定世界時（UTC）で書く。末尾の Z が UTC の印。
        measured_at = datetime.fromtimestamp(now, tz=timezone.utc)
        key = f"{equipment_id}/{measured_at:%Y%m%dT%H%M%SZ}.json"
        record = {
            "equipment_id": equipment_id,
            "measured_at": f"{measured_at:%Y-%m-%dT%H:%M:%SZ}",
            # 温度を読めなかったときは null になる。
            "temperature_c": self._read_temperature(),
        }
        body = json.dumps(record) + "\n"

        reason = self._upload(f"s3://{bucket}/{key}", body, endpoint_url)

        # 画面に出す時刻は、Pi のタイムゾーンで書く。
        at = f"{datetime.fromtimestamp(now, tz=self._tz):%H:%M}"
        to = "標準の宛先" if endpoint_url is None else "エンドポイント"
        if reason is None:
            return lamps.Result(lamps.OK, f"{at} に、{to}へ送りました")
        return lamps.Result(lamps.NG, f"{at} に、{to}へ送れませんでした（{reason}）")


# 「S3」のランプの確かめ方。直前に送った時刻を覚えておくので、関数ではなくインスタンスにしている。
check = PeriodicUpload()
