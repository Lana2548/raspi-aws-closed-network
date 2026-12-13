# VPC のルートテーブルで、経路の伝播を有効にする。
#
# 仮想プライベートゲートウェイが BGP で受け取った工場の範囲は、伝播を有効にした
# ルートテーブルにだけ入る。有効にしないと、VPC は工場への返事の送り先が分からない。
#
# 費用はかからない。01-closed-vpc と 02-vpn を先に terraform apply しておく。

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
}

# 01-closed-vpc が作った仮想プライベートゲートウェイとルートテーブルの ID を読み取る。
data "terraform_remote_state" "vpc" {
  backend = "local"

  config = {
    path = "${path.module}/../01-closed-vpc/terraform.tfstate"
  }
}

resource "aws_vpn_gateway_route_propagation" "site" {
  vpn_gateway_id = data.terraform_remote_state.vpc.outputs.vpn_gateway_id
  route_table_id = data.terraform_remote_state.vpc.outputs.route_table_id
}
