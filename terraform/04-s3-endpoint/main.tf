# S3 への入口（インターフェイス型エンドポイント）と、設備のログを置くバケット。
#
# インターフェイス型エンドポイントは、置いてある時間に課金される（東京で、アベイラビリティー
# ゾーン1つにつき1時間あたり 0.014 USD。2つに置くので 0.028 USD）。
# 作業を中断するときは、このディレクトリで terraform destroy を実行する。
#
# 01-closed-vpc を先に terraform apply しておく。
#
# このディレクトリには、後の章で使う切り替えが2つある。どちらも既定は false で、
# terraform.tfvars に行を足して terraform apply すると切り替わる。
#
#   enable_private_dns = true （「工場から名前で届くようにする」で使う）
#     増えるもの  S3 のゲートウェイ型エンドポイント（aws_vpc_endpoint.s3_gateway[0]）。
#                 01-closed-vpc のルートテーブルに、S3 宛ての行が1つ入る。
#     変わるもの  aws_vpc_endpoint.s3 の private_dns_enabled が true になり、
#                 dns_options の private_dns_only_for_inbound_resolver_endpoint が true になる。
#                 S3 の標準のホスト名を、Route 53 VPC Resolver のインバウンドエンドポイント経由で
#                 引いたときにだけ、このエンドポイントのアドレスが返るようになる。
#     差分の見込み  Plan: 1 to add, 1 to change, 0 to destroy.
#
#   restrict_endpoint_policy = true （「通してよい通信を表にする」で使う）
#     変わるもの  aws_vpc_endpoint.s3 の policy が、ログ用のバケットだけを許すものになる。
#                 もう1つのバケット（raspi-lab-other-…）へは、このエンドポイントを通れなくなる。
#     差分の見込み  Plan: 0 to add, 1 to change, 0 to destroy.
#
# 2つを同時に true にしたときは、1 to add, 1 to change になる。
# false に戻す手順は、本書では扱わない。戻すときの順序は、実機で未確認。

terraform {
  required_providers {
    aws = {
      source = "hashicorp/aws"
      # aws login で得た認証情報を読めるのは 6.23 以降。
      version = "~> 6.23"
    }
  }
}

# profile を名前で固定している。仕事用の認証情報が PC に入っていても、
# 別のアカウントに誤って作ることがない。
provider "aws" {
  region  = "ap-northeast-1"
  profile = "raspi-lab"

  # 片付けのときに、本書で作ったものをタグで探せるようにする。
  default_tags {
    tags = {
      Project = "raspi-lab"
    }
  }
}

variable "enable_private_dns" {
  description = "S3 の標準のホスト名を工場から引いたときに、インターフェイス型エンドポイントのアドレスが返るようにするか"
  type        = bool
  default     = false
}

variable "restrict_endpoint_policy" {
  description = "インターフェイス型エンドポイントを通れる宛先を、ログ用のバケットだけに絞るか"
  type        = bool
  default     = false
}

# 01-closed-vpc が作った VPC、サブネット、ルートテーブルの ID を読み取る。
data "terraform_remote_state" "vpc" {
  backend = "local"

  config = {
    path = "${path.module}/../01-closed-vpc/terraform.tfstate"
  }
}

# エンドポイントに付けるアドレスを、サブネットの範囲から決めるために読む。
data "aws_subnet" "private" {
  for_each = data.terraform_remote_state.vpc.outputs.subnet_ids

  id = each.value
}

data "aws_caller_identity" "current" {}

locals {
  s3_service_name = "com.amazonaws.ap-northeast-1.s3"

  # 工場のネットワーク。Pi から VPC への通信は、送信元が 10.10.0.1 になる。
  site_cidr = "10.10.0.0/24"

  # バケットの名前は、ほかのアカウントのものと重ねられない。アカウント ID を付けて避ける。
  logs_bucket_name  = "raspi-lab-logs-${data.aws_caller_identity.current.account_id}"
  other_bucket_name = "raspi-lab-other-${data.aws_caller_identity.current.account_id}"

  # エンドポイントに付けるアドレス。指定しないと、AWS がサブネットの空きから選ぶ。
  # Pi のファイアウォールの設定を先に書けるよう、各サブネットの範囲の10番目に決めておく。
  # 10.20.0.0/27 では 10.20.0.10、10.20.0.32/27 では 10.20.0.42 になる。
  s3_endpoint_ips = {
    for az, subnet in data.aws_subnet.private : az => cidrhost(subnet.cidr_block, 10)
  }

  # エンドポイントポリシーは、このエンドポイントを通る要求のうち、どれを通すかを決める。
  # 既定の「すべて通す」は、指定しないときに AWS が付けるものと同じ意味。
  # 省かずに書いているのは、絞った後で restrict_endpoint_policy を false に戻したときに、
  # Terraform が元のポリシーへ確実に書き戻すようにするため。
  endpoint_policy_allow_all = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AllowAll"
        Effect    = "Allow"
        Principal = "*"
        Action    = "*"
        Resource  = "*"
      },
    ]
  })

  # 絞ったときは、ログ用のバケットと、その中のオブジェクトだけを通す。
  # 操作の種類は絞らない。Pi にできる操作は、IAM ユーザーの許可（PutObject だけ）で決まる。
  endpoint_policy_logs_only = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "LogsBucketOnly"
        Effect    = "Allow"
        Principal = "*"
        Action    = "s3:*"
        Resource = [
          aws_s3_bucket.logs.arn,
          "${aws_s3_bucket.logs.arn}/*",
        ]
      },
    ]
  })

  # エンドポイント専用のホスト名。dns_entry には、リージョン全体の名前のほかに、
  # アベイラビリティーゾーンごとの名前も並ぶ（enable_private_dns が true なら、S3 の標準の名前も）。
  # リージョン全体の名前（*.vpce-＜ID＞-＜英数字＞.s3.ap-northeast-1.vpce.amazonaws.com）だけを選ぶ。
  s3_endpoint_regional_names = [
    for entry in aws_vpc_endpoint.s3.dns_entry : entry.dns_name
    if endswith(entry.dns_name, ".s3.ap-northeast-1.vpce.amazonaws.com")
    && !can(regex("-ap-northeast-1[a-z]\\.s3\\.", entry.dns_name))
  ]

  # 先頭の * を bucket に替えたものが、バケットへの要求を送る宛先になる。
  s3_endpoint_url = "https://bucket.${trimprefix(local.s3_endpoint_regional_names[0], "*.")}"
}

# 設備のログの送り先。
resource "aws_s3_bucket" "logs" {
  bucket = local.logs_bucket_name

  # 中身が残っていても、terraform destroy で消せるようにする。
  force_destroy = true

  tags = {
    Name = "raspi-lab-logs"
  }
}

# 後の章で、「許可していない宛先」の例に使うバケット。バケットポリシーは付けない。
resource "aws_s3_bucket" "other" {
  bucket = local.other_bucket_name

  force_destroy = true

  tags = {
    Name = "raspi-lab-other"
  }
}

# S3 用のインターフェイス型エンドポイントを通らない要求を拒否する。
#
# Pi は自宅の回線でインターネットにも出られるので、何もしなければ、S3 の標準の宛先にも
# 送れてしまう。拒否しておくと、送れたことが、トンネルとエンドポイントを通った証明になる。
#
# aws:SourceVpce は、要求が通ってきた VPC エンドポイントの ID。エンドポイントを通らない
# 要求には、この値そのものが無い。StringNotEquals は、値が無いときも「一致しない」と
# 判定するので、インターネットから来た要求は拒否に当たる。
#
# 拒否するのは、オブジェクトを置く操作と取り出す操作だけにしている。すべての操作を拒否すると、
# PC の Terraform もバケットを操作できなくなり、terraform destroy で消せなくなる
# （オブジェクトを消す操作も、同じ理由で拒否に入れていない）。
resource "aws_s3_bucket_policy" "logs" {
  bucket = aws_s3_bucket.logs.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyObjectAccessOutsideEndpoint"
        Effect    = "Deny"
        Principal = "*"
        Action    = ["s3:GetObject", "s3:PutObject"]
        Resource  = "${aws_s3_bucket.logs.arn}/*"
        Condition = {
          StringNotEquals = {
            "aws:SourceVpce" = aws_vpc_endpoint.s3.id
          }
        }
      },
    ]
  })
}

# エンドポイントに付けるセキュリティグループ。工場からの HTTPS だけを通す。
# 外向きの規則は書かない。エンドポイントの側から通信を始めることはない。
resource "aws_security_group" "s3_endpoint" {
  name        = "raspi-lab-s3-endpoint"
  description = "S3 interface endpoint: HTTPS from the site network"
  vpc_id      = data.terraform_remote_state.vpc.outputs.vpc_id

  tags = {
    Name = "raspi-lab-s3-endpoint"
  }
}

resource "aws_vpc_security_group_ingress_rule" "s3_endpoint_https" {
  security_group_id = aws_security_group.s3_endpoint.id
  description       = "HTTPS from the site network"

  cidr_ipv4   = local.site_cidr
  ip_protocol = "tcp"
  from_port   = 443
  to_port     = 443

  tags = {
    Name = "raspi-lab-s3-endpoint-https"
  }
}

# S3 のゲートウェイ型エンドポイント。enable_private_dns が true のときだけ作る。
#
# ゲートウェイ型は、VPC のルートテーブルに行を足すしくみで、工場からは使えない。
# ここで作るのは、インターフェイス型エンドポイントのプライベート DNS を
# 「インバウンドエンドポイント経由の問い合わせだけ」で有効にする設定が、
# 同じ VPC に S3 のゲートウェイ型エンドポイントがあることを前提にしているため。
# 無いまま有効にすると、AWS がエラーを返す。
resource "aws_vpc_endpoint" "s3_gateway" {
  count = var.enable_private_dns ? 1 : 0

  vpc_id            = data.terraform_remote_state.vpc.outputs.vpc_id
  service_name      = local.s3_service_name
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [data.terraform_remote_state.vpc.outputs.route_table_id]

  tags = {
    Name = "raspi-lab-s3-gateway"
  }

  lifecycle {
    # enable_private_dns を false に戻すときの順序を決めるために置いている（実機で未確認）。
    # AWS の文書では、ゲートウェイ型エンドポイントを消す前に、インバウンドエンドポイント
    # 経由だけに絞る設定を外す必要がある。
    # Terraform の既定は「これを消してから、これに頼っている側を変える」の順なので、
    # 「頼っている側（aws_vpc_endpoint.s3）を変えてから、これを消す」の順に入れ替える。
    create_before_destroy = true
  }
}

# S3 用のインターフェイス型エンドポイント。VPC のサブネットに IP アドレスを持つ、S3 への入口。
# 工場からは、トンネルを通って、このアドレスに届く。
resource "aws_vpc_endpoint" "s3" {
  vpc_id            = data.terraform_remote_state.vpc.outputs.vpc_id
  service_name      = local.s3_service_name
  vpc_endpoint_type = "Interface"

  subnet_ids         = [for subnet in data.aws_subnet.private : subnet.id]
  security_group_ids = [aws_security_group.s3_endpoint.id]

  # サブネットごとに、付けるアドレスを指定する。
  dynamic "subnet_configuration" {
    for_each = local.s3_endpoint_ips

    content {
      subnet_id = data.aws_subnet.private[subnet_configuration.key].id
      ipv4      = subnet_configuration.value
    }
  }

  # false のあいだ、このエンドポイントに届く名前は、エンドポイント専用のホスト名だけ。
  # true にすると、S3 の標準のホスト名でも届くようになる。
  private_dns_enabled = var.enable_private_dns

  # true のときだけ書く。この設定は、private_dns_enabled が true のときにしか指定できない。
  # 書かないあいだは、AWS が決めた値（false）がそのまま使われる。
  dynamic "dns_options" {
    for_each = var.enable_private_dns ? [true] : []

    content {
      # 標準のホスト名でこのエンドポイントのアドレスを返すのは、Route 53 VPC Resolver の
      # インバウンドエンドポイント経由の問い合わせ（工場からの問い合わせ）だけにする。
      private_dns_only_for_inbound_resolver_endpoint = true
    }
  }

  policy = var.restrict_endpoint_policy ? local.endpoint_policy_logs_only : local.endpoint_policy_allow_all

  tags = {
    Name = "raspi-lab-s3"
  }

  # ゲートウェイ型エンドポイントを先に作り、後で消す。
  depends_on = [aws_vpc_endpoint.s3_gateway]
}

# Pi に持たせる認証情報。
#
# 人が使う認証情報にはアクセスキーを作らない（「AWS を用意する」）。Pi は装置で、
# ブラウザでサインインする人がいないので、専用の IAM ユーザーにアクセスキーを作る。
# アクセスキーは期限のない鍵なので、漏れたときにできることを、許可で小さくしておく。
resource "aws_iam_user" "terminal" {
  name = "raspi-lab-terminal"

  tags = {
    Name = "raspi-lab-terminal"
  }
}

# できるのは、2つのバケットにオブジェクトを置くことだけ。読むことも、消すこともできない。
resource "aws_iam_user_policy" "terminal" {
  name = "put-objects"
  user = aws_iam_user.terminal.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "PutObjectsOnly"
        Effect = "Allow"
        Action = "s3:PutObject"
        Resource = [
          "${aws_s3_bucket.logs.arn}/*",
          "${aws_s3_bucket.other.arn}/*",
        ]
      },
    ]
  })
}

# シークレットアクセスキーは、状態ファイル（terraform.tfstate）に平文で入る。
# 状態ファイルは .gitignore で Git の管理から外してある。
resource "aws_iam_access_key" "terminal" {
  user = aws_iam_user.terminal.name
}

output "logs_bucket" {
  description = "設備のログを置くバケットの名前"
  value       = aws_s3_bucket.logs.bucket
}

output "other_bucket" {
  description = "後の章で、許可していない宛先の例に使うバケットの名前"
  value       = aws_s3_bucket.other.bucket
}

output "endpoint_id" {
  description = "S3 用のインターフェイス型エンドポイントの ID"
  value       = aws_vpc_endpoint.s3.id
}

output "endpoint_url" {
  description = "Pi から S3 へ送るときに、AWS CLI の --endpoint-url に渡す宛先"
  value       = local.s3_endpoint_url
}

output "aws_credentials" {
  description = "Pi の ~/.aws/credentials に置く中身。シークレットアクセスキーを含む"
  sensitive   = true
  value       = <<-EOT
    [default]
    aws_access_key_id = ${aws_iam_access_key.terminal.id}
    aws_secret_access_key = ${aws_iam_access_key.terminal.secret}
  EOT
}

output "aws_config" {
  description = "Pi の ~/.aws/config に置く中身"
  value       = <<-EOT
    [default]
    region = ap-northeast-1
  EOT
}
