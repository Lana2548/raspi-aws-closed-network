#!/bin/sh
# 画面アプリを、ブラウザの全画面表示で映す。
# デスクトップの起動時に ~/.config/labwc/autostart から呼ばれる。

URL="http://127.0.0.1:8080"

# 画面アプリが応答するまで待つ。先にブラウザが開くと、接続エラーのページのまま止まる。
until curl -fsS -o /dev/null "$URL/api/status"; do
  sleep 1
done

# --kiosk               全画面で開き、アドレスバーなどを出さない
# --noerrdialogs        エラーのダイアログを出さない
# --no-first-run        初回起動の案内を出さない
# --password-store=basic  キーリングのパスワードを聞かれないようにする
exec chromium --kiosk --noerrdialogs --no-first-run --password-store=basic "$URL/?kiosk"
