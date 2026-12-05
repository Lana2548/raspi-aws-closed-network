# raspi-aws-closed-network

Zenn の本「ラズパイを工場の端末にして学ぶ AWS 閉域ネットワーク」で使うコードです。
章が進むたびに、ここにファイルが増えていきます。

| ディレクトリ | 中身 |
|---|---|
| `app/` | Pi の画面に出す画面アプリ。Python の標準ライブラリだけで動く |
| `pi/` | Pi に置く設定ファイル |
| `terraform/` | AWS 側の構成。番号の順に `terraform apply` し、逆の順に `terraform destroy` する |

## 画面アプリを PC で試す

Pi が手元に無くても、画面の見た目は PC で確かめられます。
Python 3.11 以上が必要です。

```bash
cd app
python3 -m terminal --simulate
```

ブラウザで `http://127.0.0.1:8080` を開きます。

## テスト

```bash
cd app
python3 -m unittest discover -s tests
```
