# PrivateLink の両側。SaaS 事業者の役をする VPC と、そこで動く API への入口。
#
#   提供する側  SaaS 役の VPC（10.30.0.0/24）、API サーバー（EC2）、Network Load Balancer、
#               エンドポイントサービス
#   使う側      閉域の VPC（01-closed-vpc）に置く API 用のインターフェイス型エンドポイントと、
#               それに名前（api.factory.internal）を付けるプライベートホストゾーン
#
# 本物の SaaS では、提供する側は別の事業者の AWS アカウントにある。本書では、両側が見えるよう、
# 同じアカウントに両方を作る。2つの VPC のあいだには、ピアリングもルートテーブルの行も作らない。
#
# 時間で課金されるもの（東京）:
#   Network Load Balancer              1時間あたり 0.0243 USD
#   インターフェイス型エンドポイント   1時間あたり 0.014 USD × 2（アベイラビリティーゾーンの数）
#   EC2（t4g.nano）                    1時間あたり 0.0054 USD。ほかにディスクの料金が少し
# プライベートホストゾーンは月額 0.50 USD で、日割りにならない。作ってから 12 時間以内に
# 消したものは課金されない。
# 作業を中断するときは、このディレクトリで terraform destroy を実行する。
#
# 01-closed-vpc を先に terraform apply しておく。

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

# 01-closed-vpc が作った VPC とサブネットの ID を読み取る。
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

# Amazon Linux 2023（arm64）の最新の AMI の ID。AWS が、誰でも読めるパラメータとして公開している。
data "aws_ssm_parameter" "al2023_arm64" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

locals {
  # 拠点のネットワーク。Pi から VPC への通信は、送信元が 10.10.0.1 になる。
  site_cidr = "10.10.0.0/24"

  saas_vpc_cidr = "10.30.0.0/24"

  # 閉域の VPC がサブネットを持つアベイラビリティーゾーン。
  availability_zones = sort(keys(data.aws_subnet.private))

  # SaaS 役の VPC のサブネット。閉域の VPC と同じアベイラビリティーゾーンに、/27 を1つずつ置く。
  # ap-northeast-1a が 10.30.0.0/27、ap-northeast-1c が 10.30.0.32/27 になる。
  #
  # エンドポイントを置けるのは、エンドポイントサービスが使えるアベイラビリティーゾーンだけで、
  # それは Network Load Balancer を置いたアベイラビリティーゾーンと同じになる。
  # 使う側のサブネットと同じアベイラビリティーゾーンに置くのは、このため。
  saas_subnets = {
    for index, az in local.availability_zones : az => cidrsubnet(local.saas_vpc_cidr, 3, index)
  }

  # Network Load Balancer に付けるアドレス。指定しないと、AWS がサブネットの空きから選ぶ。
  # API サーバーから見える送信元がこのアドレスになるので、本と同じ値が出るように決めておく。
  # 10.30.0.10 と 10.30.0.42 になる。
  nlb_ips = {
    for az, cidr in local.saas_subnets : az => cidrhost(cidr, 10)
  }

  # API サーバーは1台だけ。1つ目のアベイラビリティーゾーンに置く。アドレスは 10.30.0.20。
  api_server_az = local.availability_zones[0]
  api_server_ip = cidrhost(local.saas_subnets[local.api_server_az], 20)

  # API サーバーが待ち受けるポート（equipment_api.py の PORT と同じ値）。
  api_server_port = 8080

  # API 用のインターフェイス型エンドポイントに付けるアドレス。各サブネットの範囲の11番目。
  # 10.20.0.0/27 では 10.20.0.11、10.20.0.32/27 では 10.20.0.43 になる。
  api_endpoint_ips = {
    for az, subnet in data.aws_subnet.private : az => cidrhost(subnet.cidr_block, 11)
  }

  # .internal は、ICANN が 2024 年 7 月に、組織の中だけで使う名前のために予約した（インターネットの
  # DNS には、この先も登録されない）。自分で決めた名前を付けても、外の名前と重ならない。
  private_zone_name = "factory.internal"
  api_host_name     = "api.${local.private_zone_name}"
}

# ---------------------------------------------------------------------------
# 提供する側（SaaS 事業者の役）
# ---------------------------------------------------------------------------

# インターネットゲートウェイも NAT ゲートウェイも作らない。ルートテーブルも作らず、
# VPC と一緒にできるメインルートテーブル（VPC の中宛ての行だけ）をそのまま使う。
# 閉域の VPC（10.20.0.0/24）への行も、拠点（10.10.0.0/24）への行も無い。
resource "aws_vpc" "saas" {
  cidr_block = local.saas_vpc_cidr

  tags = {
    Name = "raspi-lab-saas"
  }
}

resource "aws_subnet" "saas" {
  for_each = local.saas_subnets

  vpc_id            = aws_vpc.saas.id
  availability_zone = each.key
  cidr_block        = each.value

  tags = {
    Name = "raspi-lab-saas-${trimprefix(each.key, "ap-northeast-")}"
  }
}

# API サーバーに付けるセキュリティグループ。
#
# PrivateLink を通ってきた通信の送信元は、呼び出した端末のアドレスではなく、Network Load Balancer の
# プライベート IP アドレスになる（クライアントの IP アドレスを保つ設定は、PrivateLink 経由の通信には
# 働かない）。ヘルスチェックも同じアドレスから届く。このため、通す送信元は Network Load Balancer の
# 2つのアドレスだけでよい。
#
# 外向きの規則は書かない。サーバーの側から通信を始めることはない。
resource "aws_security_group" "api_server" {
  name        = "raspi-lab-api-server"
  description = "API server: requests and health checks from the load balancer"
  vpc_id      = aws_vpc.saas.id

  tags = {
    Name = "raspi-lab-api-server"
  }
}

resource "aws_vpc_security_group_ingress_rule" "api_server" {
  for_each = local.nlb_ips

  security_group_id = aws_security_group.api_server.id
  description       = "From the load balancer node in ${each.key}"

  cidr_ipv4   = "${each.value}/32"
  ip_protocol = "tcp"
  from_port   = local.api_server_port
  to_port     = local.api_server_port

  tags = {
    Name = "raspi-lab-api-server-${trimprefix(each.key, "ap-northeast-")}"
  }
}

# API サーバー。インターネットに出られないので、パッケージを足さずに起動する。
#
#   - Amazon Linux 2023 の /usr/bin/python3 は Python 3.9。equipment_api.py は標準ライブラリだけで動く。
#   - Amazon Linux 2023 は、起動のときにパッケージの更新を取りに行かない（Amazon Linux 2 までとは違う）。
#     外に出られなくても、起動の処理は止まらない。
#   - user_data のシェルスクリプトは、最初の起動で1回だけ、root で実行される。
#     スクリプトは API サーバーを systemd のサービスとして登録するので、再起動のあとも動く。
#   - t4g.nano のメモリ（512 MB）は、Amazon Linux 2023 が動く下限。パッケージの更新のような
#     重い処理はしないので、この API には足りる。
#
# キーペアも IAM ロールも付けていないので、この EC2 にはログインできない。
# 起動の記録は、aws ec2 get-console-output で読む。
resource "aws_instance" "api" {
  ami           = data.aws_ssm_parameter.al2023_arm64.insecure_value
  instance_type = "t4g.nano"

  subnet_id              = aws_subnet.saas[local.api_server_az].id
  private_ip             = local.api_server_ip
  vpc_security_group_ids = [aws_security_group.api_server.id]

  user_data = templatefile("${path.module}/user-data.sh.tftpl", {
    server_py = chomp(file("${path.module}/equipment_api.py"))
  })

  # user_data が実行されるのは最初の起動だけ。スクリプトを変えたら、EC2 を作り直す。
  user_data_replace_on_change = true

  # インスタンスの情報を読む口（IMDS）は、トークンを使う方式だけにする。
  metadata_options {
    http_tokens = "required"
  }

  # T4g は、指定しないと、CPU を使い続けたぶんが追加で課金される設定（unlimited）で起動する。
  # 追加の課金が起きない設定にする。この API には、これで足りる。
  credit_specification {
    cpu_credits = "standard"
  }

  tags = {
    Name = "raspi-lab-api"
  }

  # ディスクにも、片付けのときにタグで探せるよう、インスタンスと同じタグを付ける。
  # TODO: 実機で確かめる。プロバイダの文書は、default_tags がディスクにも付くとしている。
  #       volume_tags なしでディスクに Project が付くなら、ここは Name だけにする。
  #       付けたままで terraform plan に差分が出続けないかも見る。
  volume_tags = {
    Name    = "raspi-lab-api"
    Project = "raspi-lab"
  }

  lifecycle {
    # AWS が新しい AMI を公開するたびに、パラメータの値は変わる。
    # そのたびに EC2 を作り直さないよう、作ったときの AMI のままにする。
    ignore_changes = [ami]
  }
}

# エンドポイントサービスの手前に置く、内部向けの Network Load Balancer。80 番で受ける。
#
# セキュリティグループは付けない。付けると、PrivateLink を通ってきた通信の受信の規則は、使う側の
# 端末のアドレスで評価される。提供する側は、使う側のアドレスの範囲を知らないのが普通で、
# 使う側どうしで範囲が重なることもある。本書では、誰がつなげるかを、エンドポイントサービスの許可で決める。
# （セキュリティグループは、作るときに付けなかった Network Load Balancer には、後から付けられない。）
resource "aws_lb" "api" {
  name               = "raspi-lab-api"
  load_balancer_type = "network"
  internal           = true

  dynamic "subnet_mapping" {
    for_each = local.nlb_ips

    content {
      subnet_id            = aws_subnet.saas[subnet_mapping.key].id
      private_ipv4_address = subnet_mapping.value
    }
  }

  # 既定（false）では、Network Load Balancer は、受けたのと同じアベイラビリティーゾーンの
  # ターゲットにしか渡さない。API サーバーは1台で、片方のアベイラビリティーゾーンにしか無い。
  # true にして、もう片方の入口（10.20.0.43）から来た通信も、API サーバーに届くようにする。
  # アベイラビリティーゾーンをまたぐぶんにはデータ転送の料金がかかるが、本書の量では無視できる。
  #
  # 入口は2つあるが、API サーバーのあるアベイラビリティーゾーンが止まれば、どちらからも届かない。
  # 本番では、アベイラビリティーゾーンごとにサーバーを置く。
  enable_cross_zone_load_balancing = true

  tags = {
    Name = "raspi-lab-api"
  }
}

resource "aws_lb_target_group" "api" {
  name        = "raspi-lab-api"
  vpc_id      = aws_vpc.saas.id
  target_type = "instance"
  protocol    = "TCP"
  port        = local.api_server_port

  # ヘルスチェックは、Network Load Balancer が API サーバーに定期的に送る確認。
  # 既定の TCP（ポートが開いているか）ではなく、HTTP で /health を呼び、200 が返るかを見る。
  # 10 秒おきに確かめ、2回続けて成功したら正常とする。
  health_check {
    protocol            = "HTTP"
    path                = "/health"
    matcher             = "200"
    interval            = 10
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 2
  }

  tags = {
    Name = "raspi-lab-api"
  }
}

resource "aws_lb_target_group_attachment" "api" {
  target_group_arn = aws_lb_target_group.api.arn
  target_id        = aws_instance.api.id
}

resource "aws_lb_listener" "api" {
  load_balancer_arn = aws_lb.api.arn
  protocol          = "TCP"
  port              = 80

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }

  tags = {
    Name = "raspi-lab-api"
  }
}

# エンドポイントサービス。Network Load Balancer を、ほかの VPC から PrivateLink で使えるようにする。
#
# エンドポイントサービスは、作っただけでは誰もつなげない。つないでよい相手を、許可（allowed_principals）
# に足す。本物の SaaS では、ここに使う側の AWS アカウントを書く。本書では、使う側も同じアカウント
# なので、自分のアカウントを書く。同じアカウントのエンドポイントに許可が要るかどうかは、AWS の文書に
# 書かれていない。書いておけば、どちらの場合でもつながる。
#
# acceptance_required を false にすると、許可した相手のエンドポイントは、作った時点でつながる。
# true にすると、提供する側が1つずつ承認するまでつながらない。
resource "aws_vpc_endpoint_service" "api" {
  network_load_balancer_arns = [aws_lb.api.arn]
  acceptance_required        = false

  allowed_principals = [
    "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root",
  ]

  tags = {
    Name = "raspi-lab-api"
  }

  # リスナーができてから、つなげるようにする。消すときは、エンドポイントサービスを先に消す。
  depends_on = [aws_lb_listener.api]
}

# ---------------------------------------------------------------------------
# 使う側（閉域の VPC）
# ---------------------------------------------------------------------------

# API 用のエンドポイントに付けるセキュリティグループ。拠点からの HTTP だけを通す。
# 外向きの規則は書かない。エンドポイントの側から通信を始めることはない。
resource "aws_security_group" "api_endpoint" {
  name        = "raspi-lab-api-endpoint"
  description = "API interface endpoint: HTTP from the site network"
  vpc_id      = data.terraform_remote_state.vpc.outputs.vpc_id

  tags = {
    Name = "raspi-lab-api-endpoint"
  }
}

resource "aws_vpc_security_group_ingress_rule" "api_endpoint_http" {
  security_group_id = aws_security_group.api_endpoint.id
  description       = "HTTP from the site network"

  cidr_ipv4   = local.site_cidr
  ip_protocol = "tcp"
  from_port   = 80
  to_port     = 80

  tags = {
    Name = "raspi-lab-api-endpoint-http"
  }
}

# API 用のインターフェイス型エンドポイント。閉域の VPC のサブネットに IP アドレスを持つ、API への入口。
# S3 用のエンドポイント（04-s3-endpoint）との違いは、service_name が AWS のサービスではなく、
# 上で作ったエンドポイントサービスであること。
resource "aws_vpc_endpoint" "api" {
  vpc_id            = data.terraform_remote_state.vpc.outputs.vpc_id
  service_name      = aws_vpc_endpoint_service.api.service_name
  vpc_endpoint_type = "Interface"

  subnet_ids         = [for subnet in data.aws_subnet.private : subnet.id]
  security_group_ids = [aws_security_group.api_endpoint.id]

  # サブネットごとに、付けるアドレスを指定する。
  dynamic "subnet_configuration" {
    for_each = local.api_endpoint_ips

    content {
      subnet_id = data.aws_subnet.private[subnet_configuration.key].id
      ipv4      = subnet_configuration.value
    }
  }

  # エンドポイントサービスの側で名前を用意していないので、有効にできない。
  # 名前は、下のプライベートホストゾーンで付ける。
  private_dns_enabled = false

  tags = {
    Name = "raspi-lab-api"
  }

  lifecycle {
    # エンドポイントを置けるのは、エンドポイントサービスが使えるアベイラビリティーゾーンだけ。
    precondition {
      condition = alltrue([
        for az in local.availability_zones : contains(aws_vpc_endpoint_service.api.availability_zones, az)
      ])
      error_message = "エンドポイントサービスが、閉域の VPC のサブネットと同じアベイラビリティーゾーンで使えません。Network Load Balancer を置いたサブネットのアベイラビリティーゾーンを確かめてください。"
    }
  }
}

# 閉域の VPC の中でだけ引ける名前。プライベートホストゾーンは、関連付けた VPC の DNS サーバーだけが答える。
# 拠点からは、インバウンドエンドポイント（05-dns-resolver）を通して引く。
# 関連付ける VPC は、DNS の2つの設定（enable_dns_support と enable_dns_hostnames）が
# 有効でなければならない。01-closed-vpc で有効にしてある。
resource "aws_route53_zone" "factory_internal" {
  name    = local.private_zone_name
  comment = "raspi-lab: names that resolve only inside the closed VPC"

  vpc {
    vpc_id = data.terraform_remote_state.vpc.outputs.vpc_id
  }

  tags = {
    Name = "raspi-lab-factory-internal"
  }
}

# api.factory.internal を、API 用のエンドポイントの2つのアドレスに向ける。
#
# エンドポイントの DNS 名へのエイリアスレコードにする方法もある。本書では、アドレスを上で
# 決めてあり、エンドポイントとレコードが同じ値（api_endpoint_ips）を使うので、アドレスを
# 直接書く A レコードにしている。名前を引いたときに何が返るかが、このファイルだけで分かる。
resource "aws_route53_record" "api" {
  zone_id = aws_route53_zone.factory_internal.zone_id
  name    = local.api_host_name
  type    = "A"
  ttl     = 60
  records = [for az in local.availability_zones : local.api_endpoint_ips[az]]

  # エンドポイントができてから、名前を引けるようにする。
  depends_on = [aws_vpc_endpoint.api]
}

# 出力は、本の「確かめる」と「つまずいたら」のコマンドが読むものだけにしている。

output "endpoint_service_id" {
  description = "エンドポイントサービスの ID（提供する側）。つながっているエンドポイントを見るのに使う"
  value       = aws_vpc_endpoint_service.api.id
}

output "saas_vpc_id" {
  description = "SaaS 役の VPC の ID"
  value       = aws_vpc.saas.id
}

output "target_group_arn" {
  description = "Network Load Balancer のターゲットグループの ARN。API サーバーの状態を見るのに使う"
  value       = aws_lb_target_group.api.arn
}

output "api_server_instance_id" {
  description = "API サーバーの EC2 の ID。起動の記録を読むのに使う"
  value       = aws_instance.api.id
}

output "private_zone_id" {
  description = "プライベートホストゾーン factory.internal の ID"
  value       = aws_route53_zone.factory_internal.zone_id
}
