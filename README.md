# raspi-aws-closed-network

Zenn の本「ラズパイを工場の端末にして学ぶ AWS 閉域ネットワーク」で使うコードです。
章が進むたびに、ここにファイルが増えていきます。

| ディレクトリ | 中身 |
|---|---|
| `app/` | Pi の画面に出す画面アプリ。Python の標準ライブラリだけで動く |
| `pi/` | Pi に置く設定ファイル |
| `terraform/` | AWS 側の構成。番号の順に `terraform apply` し、片付けるときは逆の順に `terraform destroy` する。`00-budget` は消し忘れに気づくための予算なので、消さずに残す |
| `scripts/` | 片付けのあとに、消し残しを数えるスクリプト。AWS を読むだけで、何も消さない |

## 画面アプリを PC で試す

Pi が手元に無くても、画面の見た目は PC で確かめられます。

```bash
cd app
python3 -m terminal --simulate
```

ブラウザで `http://127.0.0.1:8080` を開きます。

Python 3.11 以上が必要です。
macOS に最初から入っている `python3` は 3.9 のため、`No module named 'tomllib'` と出て起動しません。
そのときは、3.11 以上の Python を入れて、その `python3` で実行します。

## テスト

```bash
cd app
python3 -m unittest discover -s tests
```
