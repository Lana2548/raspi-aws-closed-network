# インターネットへの出口を持たない VPC と、拠点との接続口。
#
# インターネットゲートウェイも NAT ゲートウェイも作らない。ルートテーブルにあるのは
# VPC の中宛ての行だけなので、この VPC の中のものは外へ出られず、外からも入れない。
#
# 時間で課金される VPN 接続とエンドポイントは、後の章の別のディレクトリで作る。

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

locals {
  vpc_cidr = "10.20.0.0/24"

  # アベイラビリティーゾーンごとに1つずつ置く。後の章で、エンドポイントを両方に置く。
  # /27 は 32 個の範囲で、うち 5 個は AWS が使うため、置けるのは 27 個。
  subnets = {
    "ap-northeast-1a" = "10.20.0.0/27"
    "ap-northeast-1c" = "10.20.0.32/27"
  }
}

resource "aws_vpc" "closed" {
  cidr_block = local.vpc_cidr

  # 後の章で、エンドポイントに名前で届くようにするために要る。
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = "raspi-lab-closed"
  }
}

resource "aws_subnet" "private" {
  for_each = local.subnets

  vpc_id            = aws_vpc.closed.id
  availability_zone = each.key
  cidr_block        = each.value

  tags = {
    Name = "raspi-lab-closed-${trimprefix(each.key, "ap-northeast-")}"
  }
}

# 行を1つも書かない。AWS が自動で入れる、VPC の中宛ての行だけになる。
# インターネットゲートウェイへの行が無いので、このルートテーブルを使うサブネットは
# プライベートサブネットになる。
resource "aws_route_table" "private" {
  vpc_id = aws_vpc.closed.id

  tags = {
    Name = "raspi-lab-closed"
  }
}

resource "aws_route_table_association" "private" {
  for_each = aws_subnet.private

  subnet_id      = each.value.id
  route_table_id = aws_route_table.private.id
}

# 拠点とのトンネルをつなぐ接続口。この章では VPC に取り付けるだけで、
# まだどこにもつながっていない。
resource "aws_vpn_gateway" "site" {
  vpc_id = aws_vpc.closed.id

  # BGP で経路を交換するときに、AWS の側が名乗る番号。指定しないときの値と同じ。
  amazon_side_asn = 64512

  tags = {
    Name = "raspi-lab"
  }
}

output "vpc_id" {
  description = "VPC の ID"
  value       = aws_vpc.closed.id
}

output "subnet_ids" {
  description = "アベイラビリティーゾーンの名前から、サブネットの ID を引く表"
  value       = { for az, subnet in aws_subnet.private : az => subnet.id }
}

output "route_table_id" {
  description = "2つのサブネットが使うルートテーブルの ID"
  value       = aws_route_table.private.id
}

output "vpn_gateway_id" {
  description = "仮想プライベートゲートウェイの ID"
  value       = aws_vpn_gateway.site.id
}
