# 工場から VPC の DNS サーバーに尋ねるための受け口（インバウンドエンドポイント）。
#
# VPC には、Route 53 VPC Resolver という DNS サーバーが最初から付いている
# （以前の名前は Route 53 Resolver）。この DNS サーバーは、VPC の外からは使えない。
# インバウンドエンドポイントは、VPC のサブネットに IP アドレスを持ち、そこに届いた
# 問い合わせを Route 53 VPC Resolver に取り次ぐ。工場からは、トンネルを通って、このアドレスに届く。
#
# インバウンドエンドポイントは、置いてある時間に課金される（IP アドレス1つにつき1時間あたり
# 0.125 USD。2つ置くので 0.25 USD）。本書で作るもののうち、最も高い。
# 作業を中断するときは、まずこのディレクトリで terraform destroy を実行する。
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

# インバウンドエンドポイントに付けるアドレスを、サブネットの範囲から決めるために読む。
data "aws_subnet" "private" {
  for_each = data.terraform_remote_state.vpc.outputs.subnet_ids

  id = each.value
}

locals {
  # 工場のネットワーク。Pi から VPC への通信は、送信元が 10.10.0.1 になる。
  site_cidr = "10.10.0.0/24"

  # インバウンドエンドポイントに付けるアドレス。指定しないと、AWS がサブネットの空きから選ぶ。
  # Pi の DNS サーバーの設定（pi/dns/）に転送先として書くので、各サブネットの範囲の12番目に決めておく。
  # 10.20.0.0/27 では 10.20.0.12、10.20.0.32/27 では 10.20.0.44 になる。
  inbound_endpoint_ips = {
    for az, subnet in data.aws_subnet.private : az => cidrhost(subnet.cidr_block, 12)
  }
}

# インバウンドエンドポイントに付けるセキュリティグループ。工場からの DNS の問い合わせだけを通す。
# 外向きの規則は書かない。返事は、通した問い合わせへの応答として戻る。
resource "aws_security_group" "inbound_endpoint" {
  name        = "raspi-lab-dns-inbound"
  description = "Resolver inbound endpoint: DNS from the site network"
  vpc_id      = data.terraform_remote_state.vpc.outputs.vpc_id

  tags = {
    Name = "raspi-lab-dns-inbound"
  }
}

# DNS の問い合わせは、ふつう UDP の 53 番で送る。応答が UDP に収まらない大きさのときは、
# TCP の 53 番で送り直す。AWS は、両方を通すことを求めている。
resource "aws_vpc_security_group_ingress_rule" "inbound_endpoint_dns" {
  for_each = toset(["udp", "tcp"])

  security_group_id = aws_security_group.inbound_endpoint.id
  description       = "DNS over ${upper(each.key)} from the site network"

  cidr_ipv4   = local.site_cidr
  ip_protocol = each.key
  from_port   = 53
  to_port     = 53

  tags = {
    Name = "raspi-lab-dns-inbound-${each.key}"
  }
}

# インバウンドエンドポイント。IP アドレスは2つ以上を指定する決まりなので、
# 2つのアベイラビリティーゾーンに1つずつ置く。
resource "aws_route53_resolver_endpoint" "inbound" {
  name      = "raspi-lab-inbound"
  direction = "INBOUND"

  security_group_ids = [aws_security_group.inbound_endpoint.id]

  # サブネットごとに、付けるアドレスを指定する。
  dynamic "ip_address" {
    for_each = local.inbound_endpoint_ips

    content {
      subnet_id = data.aws_subnet.private[ip_address.key].id
      ip        = ip_address.value
    }
  }

  tags = {
    Name = "raspi-lab-inbound"
  }
}

output "inbound_endpoint_id" {
  description = "インバウンドエンドポイントの ID"
  value       = aws_route53_resolver_endpoint.inbound.id
}

output "inbound_endpoint_ips" {
  description = "インバウンドエンドポイントの IP アドレス。Pi の DNS サーバーが、S3 の名前の問い合わせを転送する先"
  value       = sort([for address in aws_route53_resolver_endpoint.inbound.ip_address : address.ip])
}
