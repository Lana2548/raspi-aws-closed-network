import json
import subprocess
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from terminal import check_s3, lamps

JST = timezone(timedelta(hours=9))

# 協定世界時の 2026-12-06 05:18:00。日本時間では 14:18。
NOW = datetime(2026, 12, 6, 5, 18, 0, tzinfo=timezone.utc).timestamp()

BUCKET = "raspi-lab-logs-123456789012"
ENDPOINT_URL = "https://bucket.vpce-0123456789abcdef0-abcdefgh.s3.ap-northeast-1.vpce.amazonaws.com"
SECTION = {"bucket": BUCKET, "endpoint_url": ENDPOINT_URL}
CONFIG = {"terminal": {"equipment_id": "press-01"}, "s3": SECTION}

DENIED_BY_BUCKET_POLICY = (
    "upload failed: - to s3://raspi-lab-logs-123456789012/press-01/20261206T051800Z.json "
    "An error occurred (AccessDenied) when calling the PutObject operation: "
    "User: arn:aws:iam::123456789012:user/raspi-lab-terminal is not authorized to perform: s3:PutObject "
    'on resource: "arn:aws:s3:::raspi-lab-logs-123456789012/press-01/20261206T051800Z.json" '
    "with an explicit deny in a resource-based policy\n"
)


class FakeUpload:
    """AWS CLI の代わり。呼ばれた内容を覚え、決めておいた結果を返す。"""

    def __init__(self, reason=None):
        self.reason = reason
        self.calls = []

    def __call__(self, destination, body, endpoint_url):
        self.calls.append((destination, body, endpoint_url))
        return self.reason


class PeriodicUploadTest(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.upload = FakeUpload()
        self.check = self.make_check()

    def make_check(self, temperature=47.2):
        return check_s3.PeriodicUpload(
            upload=self.upload,
            read_temperature=lambda: temperature,
            clock=lambda: self.now,
            tz=JST,
        )

    def test_sends_the_temperature_through_the_endpoint(self):
        result = self.check(SECTION, CONFIG)

        self.assertEqual(result.state, lamps.OK)
        self.assertEqual(result.detail, "14:18 に、エンドポイントへ送りました")
        self.assertEqual(len(self.upload.calls), 1)
        destination, body, endpoint_url = self.upload.calls[0]
        self.assertEqual(destination, f"s3://{BUCKET}/press-01/20261206T051800Z.json")
        self.assertEqual(endpoint_url, ENDPOINT_URL)
        self.assertTrue(body.endswith("\n"))
        self.assertEqual(
            json.loads(body),
            {"equipment_id": "press-01", "measured_at": "2026-12-06T05:18:00Z", "temperature_c": 47.2},
        )

    def test_without_endpoint_url_sends_to_the_standard_destination(self):
        result = self.check({"bucket": BUCKET}, CONFIG)

        self.assertEqual(result.state, lamps.OK)
        self.assertEqual(result.detail, "14:18 に、標準の宛先へ送りました")
        self.assertIsNone(self.upload.calls[0][2])

    def test_returns_the_last_result_until_the_interval_passes(self):
        first = self.check(SECTION, CONFIG)

        self.now += 59
        second = self.check(SECTION, CONFIG)

        self.assertIs(second, first)
        self.assertEqual(len(self.upload.calls), 1)

    def test_sends_again_when_the_interval_has_passed(self):
        self.check(SECTION, CONFIG)

        self.now += 60
        result = self.check(SECTION, CONFIG)

        self.assertEqual(result.detail, "14:19 に、エンドポイントへ送りました")
        self.assertEqual(
            [call[0] for call in self.upload.calls],
            [
                f"s3://{BUCKET}/press-01/20261206T051800Z.json",
                f"s3://{BUCKET}/press-01/20261206T051900Z.json",
            ],
        )

    def test_interval_can_be_changed_in_the_config(self):
        section = {**SECTION, "interval_seconds": 10}
        self.check(section, CONFIG)

        self.now += 9
        self.check(section, CONFIG)
        self.assertEqual(len(self.upload.calls), 1)

        self.now += 1
        self.check(section, CONFIG)
        self.assertEqual(len(self.upload.calls), 2)

    def test_failure_is_ng_with_the_reason(self):
        self.upload.reason = "バケットポリシーで拒否されました"

        result = self.check({"bucket": BUCKET}, CONFIG)

        self.assertEqual(result.state, lamps.NG)
        self.assertEqual(result.detail, "14:18 に、標準の宛先へ送れませんでした（バケットポリシーで拒否されました）")

    def test_failure_is_not_retried_until_the_interval_passes(self):
        self.upload.reason = "送り先につながりません"
        first = self.check(SECTION, CONFIG)

        self.now += 5
        second = self.check(SECTION, CONFIG)

        self.assertIs(second, first)
        self.assertEqual(len(self.upload.calls), 1)

    def test_recovers_at_the_next_interval(self):
        self.upload.reason = "送り先につながりません"
        self.check(SECTION, CONFIG)

        self.upload.reason = None
        self.now += 60
        result = self.check(SECTION, CONFIG)

        self.assertEqual(result.state, lamps.OK)

    def test_sends_at_once_when_the_destination_or_the_equipment_changes(self):
        self.check(SECTION, CONFIG)
        changes = (
            ({"bucket": BUCKET}, CONFIG),
            ({"bucket": "raspi-lab-other-123456789012"}, CONFIG),
            ({"bucket": "raspi-lab-other-123456789012"}, {"terminal": {"equipment_id": "press-02"}}),
        )

        for count, (section, config) in enumerate(changes, start=2):
            with self.subTest(section=section, config=config):
                self.now += 5
                self.check(section, config)

                self.assertEqual(len(self.upload.calls), count)

        self.assertEqual(self.upload.calls[-1][0], "s3://raspi-lab-other-123456789012/press-02/20261206T051815Z.json")

    def test_sends_at_once_when_the_clock_went_back(self):
        self.check(SECTION, CONFIG)

        self.now -= 3600
        self.check(SECTION, CONFIG)

        self.assertEqual(len(self.upload.calls), 2)

    def test_unreadable_temperature_is_sent_as_null(self):
        check = self.make_check(temperature=None)

        result = check(SECTION, CONFIG)

        self.assertEqual(result.state, lamps.OK)
        self.assertIsNone(json.loads(self.upload.calls[0][1])["temperature_c"])

    def test_value_that_is_not_a_bucket_name_never_reaches_the_command(self):
        values = (None, "", "ab", "-rf", "Raspi-Lab", "bucket/../other", "bucket name", "a" * 64, BUCKET + "\n", 5)
        for bucket in values:
            with self.subTest(bucket=bucket):
                result = self.check({"bucket": bucket}, CONFIG)

                self.assertEqual(result.state, lamps.NG)
                self.assertIn("bucket", result.detail)
        self.assertEqual(self.upload.calls, [])

    def test_value_that_is_not_an_endpoint_url_never_reaches_the_command(self):
        values = (
            "",
            "--no-verify-ssl",
            "https://example.com",
            ENDPOINT_URL.replace("https://", "http://"),
            ENDPOINT_URL.replace("bucket.", ""),
            ENDPOINT_URL + "/",
            ENDPOINT_URL + ".example.com",
            ENDPOINT_URL + "\n",
            5,
        )
        for endpoint_url in values:
            with self.subTest(endpoint_url=endpoint_url):
                result = self.check({"bucket": BUCKET, "endpoint_url": endpoint_url}, CONFIG)

                self.assertEqual(result.state, lamps.NG)
                self.assertIn("endpoint_url", result.detail)
        self.assertEqual(self.upload.calls, [])

    def test_interval_must_be_a_number_of_seconds_in_range(self):
        for interval in (0, 9, -60, 86401, "60", True, float("nan"), float("inf")):
            with self.subTest(interval=interval):
                result = self.check({**SECTION, "interval_seconds": interval}, CONFIG)

                self.assertEqual(result.state, lamps.NG)
                self.assertIn("interval_seconds", result.detail)
        self.assertEqual(self.upload.calls, [])

    def test_equipment_id_that_cannot_be_a_key_never_reaches_the_command(self):
        configs = (
            {},
            {"terminal": {}},
            {"terminal": "press-01"},
            {"terminal": {"equipment_id": ""}},
            {"terminal": {"equipment_id": "../press-01"}},
            {"terminal": {"equipment_id": "press 01"}},
            {"terminal": {"equipment_id": "-press"}},
            {"terminal": {"equipment_id": "未設定"}},
            {"terminal": {"equipment_id": 1}},
        )
        for config in configs:
            with self.subTest(config=config):
                result = self.check(SECTION, config)

                self.assertEqual(result.state, lamps.NG)
                self.assertIn("equipment_id", result.detail)
        self.assertEqual(self.upload.calls, [])

    def test_fits_the_lamp_evaluation(self):
        result = lamps.evaluate(CONFIG, {"s3": self.check})

        s3 = result[2]
        self.assertEqual(s3["key"], "s3")
        self.assertEqual(s3["state"], lamps.OK)


class UploadWithAwsCliTest(unittest.TestCase):
    DESTINATION = f"s3://{BUCKET}/press-01/20261206T051800Z.json"
    BODY = '{"temperature_c": 47.2}\n'

    def run_upload(self, endpoint_url, returncode=0, stderr=""):
        with mock.patch.object(subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], returncode, stdout="", stderr=stderr)

            reason = check_s3.upload_with_aws_cli(self.DESTINATION, self.BODY, endpoint_url)

        return reason, run

    def test_sends_the_body_from_stdin_through_the_endpoint(self):
        reason, run = self.run_upload(ENDPOINT_URL)

        self.assertIsNone(reason)
        expected = ["aws", "s3", "cp", "-", self.DESTINATION, "--only-show-errors"]
        expected += ["--cli-connect-timeout", "5", "--cli-read-timeout", "10"]
        expected += ["--endpoint-url", ENDPOINT_URL]
        self.assertEqual(run.call_args.args[0], expected)
        self.assertEqual(run.call_args.kwargs["input"], self.BODY)
        self.assertEqual(run.call_args.kwargs["timeout"], check_s3.COMMAND_TIMEOUT_SECONDS)

    def test_without_endpoint_url_the_option_is_not_passed(self):
        reason, run = self.run_upload(None)

        self.assertIsNone(reason)
        self.assertNotIn("--endpoint-url", run.call_args.args[0])

    def test_leaves_the_retry_to_the_next_interval(self):
        _, run = self.run_upload(ENDPOINT_URL)

        env = run.call_args.kwargs["env"]
        self.assertEqual(env["AWS_MAX_ATTEMPTS"], "1")
        # ほかの環境変数（HOME、PATH など）は、そのまま渡す。
        self.assertGreater(len(env), 1)

    def test_failure_is_explained(self):
        reason, _ = self.run_upload(None, returncode=1, stderr=DENIED_BY_BUCKET_POLICY)

        self.assertEqual(reason, "バケットポリシーで拒否されました")

    def test_missing_command_and_timeout_are_reasons_not_exceptions(self):
        cases = (
            (FileNotFoundError(2, "No such file or directory"), "aws コマンドがありません"),
            (subprocess.TimeoutExpired("aws", 15), "aws コマンドが時間内に終わりません"),
            (PermissionError(13, "Permission denied"), "aws コマンドを実行できません。Permission denied"),
        )
        for error, expected in cases:
            with self.subTest(error=error):
                with mock.patch.object(subprocess, "run", side_effect=error):
                    reason = check_s3.upload_with_aws_cli(self.DESTINATION, self.BODY, ENDPOINT_URL)

                self.assertEqual(reason, expected)


class ExplainFailureTest(unittest.TestCase):
    PREFIX = "upload failed: - to s3://raspi-lab-other-123456789012/press-01/20261206T051800Z.json "
    DENIED = (
        "An error occurred (AccessDenied) when calling the PutObject operation: "
        "User: arn:aws:iam::123456789012:user/raspi-lab-terminal is not authorized to perform: s3:PutObject "
    )

    def test_known_failures(self):
        cases = (
            (DENIED_BY_BUCKET_POLICY, "バケットポリシーで拒否されました"),
            (
                self.PREFIX + self.DENIED + "because no VPC endpoint policy allows the s3:PutObject action\n",
                "エンドポイントポリシーで拒否されました",
            ),
            (
                self.PREFIX + self.DENIED + "because no identity-based policy allows the s3:PutObject action\n",
                "IAM ポリシーで拒否されました",
            ),
            (
                self.PREFIX + "An error occurred (AccessDenied) when calling the PutObject operation: Access Denied\n",
                "AccessDenied で拒否されました",
            ),
            (
                self.PREFIX + "An error occurred (InvalidAccessKeyId) when calling the PutObject operation: "
                "The AWS Access Key Id you provided does not exist in our records.\n",
                "アクセスキーが正しくありません",
            ),
            (
                self.PREFIX + "An error occurred (NoSuchBucket) when calling the PutObject operation: "
                "The specified bucket does not exist\n",
                "バケットがありません",
            ),
            (
                self.PREFIX + "An error occurred (RequestTimeTooSkewed) when calling the PutObject operation: "
                "The difference between the request time and the current time is too large.\n",
                "S3 が RequestTimeTooSkewed のエラーを返しました",
            ),
            (
                self.PREFIX + f'Could not connect to the endpoint URL: "{ENDPOINT_URL}/press-01/x.json"\n',
                "送り先につながりません",
            ),
            (
                self.PREFIX + f'Connect timeout on endpoint URL: "{ENDPOINT_URL}/press-01/x.json"\n',
                "送り先につながりません",
            ),
            (
                self.PREFIX + f'Read timeout on endpoint URL: "{ENDPOINT_URL}/press-01/x.json"\n',
                "応答が時間内に返りません",
            ),
            (self.PREFIX + "Unable to locate credentials\n", "認証情報がありません"),
        )
        for stderr, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(check_s3.explain_failure(stderr), expected)

    def test_unknown_failure_shows_the_last_line_shortened(self):
        stderr = "\nusage: aws [options] <command>\n\naws: error: " + "x" * 200 + "\n"

        reason = check_s3.explain_failure(stderr)

        self.assertEqual(reason, "aws コマンドの出力: aws: error: " + "x" * 68)

    def test_empty_output(self):
        self.assertEqual(check_s3.explain_failure(""), "aws コマンドが失敗しました")


class ModuleTest(unittest.TestCase):
    def test_check_is_what_the_lamp_calls(self):
        self.assertIsInstance(check_s3.check, check_s3.PeriodicUpload)
        self.assertTrue(callable(check_s3.check))


if __name__ == "__main__":
    unittest.main()
