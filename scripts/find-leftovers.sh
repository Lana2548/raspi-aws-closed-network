#!/bin/sh
# 消し残しを探す。本書で作るリソースを、種類ごとに数える。
#
# 読み取り（describe、list）だけを行い、何も消さない。
# 本書の実習だけに使うアカウントを前提に、東京リージョンにあるものを、タグに頼らずすべて数える。
# ホストゾーン、バケット、IAM ユーザーはリージョンに属さないが、同じ指定のまま数えられる。
#
# 使い方: sh scripts/find-leftovers.sh
# 終了コード: 0 は残りなし、1 は残りあり。それ以外は、AWS への問い合わせの失敗。

set -eu

PROFILE="raspi-lab"
REGION="ap-northeast-1"

leftovers=0

# 数を1つ問い合わせて、1行で出す。0 でなければ、消し残しとして数える。
# 問い合わせに失敗したときは、ここで止まる（0 と表示して先へ進むことはない）。
count() {
  label="$1"
  shift
  n="$(aws "$@" --profile "$PROFILE" --region "$REGION" --output json)"
  printf '%3s  %s\n' "$n" "$label"
  if [ "$n" != "0" ]; then
    leftovers=$((leftovers + 1))
  fi
}

# 消した直後の VPN 接続やゲートウェイは、deleted の状態でしばらく一覧に残る。
# 終了した EC2（terminated）も同じ。これらは数えない。
# deleting（消している途中）は数える。数分おいて実行し直すと 0 になる。

echo "時間や月で課金されるもの"
count "VPN 接続" \
  ec2 describe-vpn-connections \
  --filters Name=state,Values=pending,available,deleting \
  --query 'length(VpnConnections || `[]`)'
count "VPC エンドポイント" \
  ec2 describe-vpc-endpoints \
  --filters Name=vpc-endpoint-state,Values=pendingAcceptance,pending,available,deleting,rejected,failed \
  --query 'length(VpcEndpoints || `[]`)'
count "インバウンドエンドポイント" \
  route53resolver list-resolver-endpoints \
  --query 'length(ResolverEndpoints || `[]`)'
count "ロードバランサー" \
  elbv2 describe-load-balancers \
  --query 'length(LoadBalancers || `[]`)'
count "EC2 インスタンス" \
  ec2 describe-instances \
  --filters Name=instance-state-name,Values=pending,running,shutting-down,stopping,stopped \
  --query 'length(Reservations[].Instances[] || `[]`)'
count "EBS ボリューム" \
  ec2 describe-volumes \
  --query 'length(Volumes || `[]`)'
count "ホストゾーン" \
  route53 list-hosted-zones \
  --query 'length(HostedZones || `[]`)'

echo
echo "課金はされないが、残っていれば消し忘れのもの"
# エンドポイントサービスは、状態で絞らずに数える。消した後も一覧に残るかは未確認で、
# 残る場合は、0 にならない（残っているものを見落とすよりは安全な側）。
count "エンドポイントサービス" \
  ec2 describe-vpc-endpoint-service-configurations \
  --query 'length(ServiceConfigurations || `[]`)'
count "ターゲットグループ" \
  elbv2 describe-target-groups \
  --query 'length(TargetGroups || `[]`)'
count "カスタマーゲートウェイ" \
  ec2 describe-customer-gateways \
  --filters Name=state,Values=pending,available,deleting \
  --query 'length(CustomerGateways || `[]`)'
count "仮想プライベートゲートウェイ" \
  ec2 describe-vpn-gateways \
  --filters Name=state,Values=pending,available,deleting \
  --query 'length(VpnGateways || `[]`)'
count "VPC（デフォルト VPC を除く）" \
  ec2 describe-vpcs \
  --filters Name=is-default,Values=false \
  --query 'length(Vpcs || `[]`)'
count "raspi-lab- で始まるバケット" \
  s3api list-buckets \
  --query 'length(Buckets[?starts_with(Name, `"raspi-lab-"`)] || `[]`)'
count "IAM ユーザー raspi-lab-terminal" \
  iam list-users \
  --query 'length(Users[?UserName==`"raspi-lab-terminal"`] || `[]`)'

echo
if [ "$leftovers" -eq 0 ]; then
  echo "消し残しは見つかりませんでした。"
else
  echo "0 でない行が ${leftovers} 個あります。"
  exit 1
fi
