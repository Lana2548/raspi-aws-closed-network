# 拠点（Pi）と AWS を結ぶ Site-to-Site VPN。
#
# VPN 接続は、置いてある時間に課金される（東京で1時間あたり 0.048 USD）。
# トンネルの外側のアドレス2つにも、パブリック IPv4 アドレスの料金がかかる（0.005 USD × 2）。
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
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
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

variable "site_public_ip" {
  description = "自宅の回線が外に対して使っている IPv4 アドレス。terraform.tfvars に書く"
  type        = string

  validation {
    condition = alltrue([
      can(regex("^[0-9]{1,3}(\\.[0-9]{1,3}){3}$", var.site_public_ip)),
      can(cidrhost("${var.site_public_ip}/32", 0)),
    ])
    error_message = "IPv4 アドレスを 203.0.113.25 の形で書いてください。空のときは、アドレスの問い合わせに失敗しています。"
  }
}

# 01-closed-vpc が作った仮想プライベートゲートウェイの ID を読み取る。
data "terraform_remote_state" "vpc" {
  backend = "local"

  config = {
    path = "${path.module}/../01-closed-vpc/terraform.tfstate"
  }
}

locals {
  # BGP で経路を交換するときに、拠点の側が名乗る番号。AWS の側は 64512。
  site_asn = 65010

  # トンネルの内側のアドレスの範囲。AWS は、指定しないと無作為に選ぶ。
  # Pi の設定を先に書けるよう、ここで決めておく。
  tunnel_inside_cidrs = {
    tunnel1 = "169.254.10.0/30"
    tunnel2 = "169.254.20.0/30"
  }
}

# 事前共有鍵。トンネルの両端が同じ鍵を持っていることで、互いを確かめる。
# AWS の決まりで、使えるのは英数字とピリオドと下線、先頭に 0 は置けない。
# 英字だけにして、どちらの決まりにも当たらないようにしている。
resource "random_password" "psk" {
  for_each = local.tunnel_inside_cidrs

  length  = 32
  special = false
  numeric = false
}

# 拠点の側の装置を AWS に登録したもの。Pi は自宅のルーターの内側にいるので、
# アドレスにはルーターが外に対して使っているものを書く。
resource "aws_customer_gateway" "site" {
  type        = "ipsec.1"
  ip_address  = var.site_public_ip
  bgp_asn     = local.site_asn
  device_name = "factory-terminal"

  tags = {
    Name = "raspi-lab-site"
  }
}

resource "aws_vpn_connection" "site" {
  type                = "ipsec.1"
  vpn_gateway_id      = data.terraform_remote_state.vpc.outputs.vpn_gateway_id
  customer_gateway_id = aws_customer_gateway.site.id

  # 経路を BGP で交換する方式にする。この方式は、作った後では変えられない。
  static_routes_only = false

  tunnel1_inside_cidr   = local.tunnel_inside_cidrs.tunnel1
  tunnel1_ike_versions  = ["ikev2"]
  tunnel1_preshared_key = random_password.psk["tunnel1"].result

  tunnel2_inside_cidr   = local.tunnel_inside_cidrs.tunnel2
  tunnel2_ike_versions  = ["ikev2"]
  tunnel2_preshared_key = random_password.psk["tunnel2"].result

  tags = {
    Name = "raspi-lab-site"
  }

  lifecycle {
    # Pi の側の設定（pi/vpn-interfaces.service）は、範囲の1つ目を AWS、2つ目を Pi が
    # 使う前提で書いてある。AWS の割り当てがこの前提と違ったら、ここで止める。
    postcondition {
      condition = alltrue([
        self.tunnel1_vgw_inside_address == cidrhost(local.tunnel_inside_cidrs.tunnel1, 1),
        self.tunnel1_cgw_inside_address == cidrhost(local.tunnel_inside_cidrs.tunnel1, 2),
        self.tunnel2_vgw_inside_address == cidrhost(local.tunnel_inside_cidrs.tunnel2, 1),
        self.tunnel2_cgw_inside_address == cidrhost(local.tunnel_inside_cidrs.tunnel2, 2),
      ])
      error_message = "トンネルの内側のアドレスの割り当てが、Pi の側の設定の前提と違います。terraform state show aws_vpn_connection.site で実際の値を見て、pi/vpn-interfaces.service と画面アプリの設定を合わせてください。"
    }
  }
}

output "vpn_connection_id" {
  description = "VPN 接続の ID"
  value       = aws_vpn_connection.site.id
}

output "tunnel_outside_addresses" {
  description = "AWS の側の、トンネルの外側のアドレス。Pi はここへ向けてトンネルを張る"
  value = [
    aws_vpn_connection.site.tunnel1_address,
    aws_vpn_connection.site.tunnel2_address,
  ]
}

output "swanctl_conf" {
  description = "Pi の /etc/swanctl/conf.d/aws.conf に置く設定。事前共有鍵を含む"
  sensitive   = true
  value = templatefile("${path.module}/swanctl.conf.tftpl", {
    site_public_ip = var.site_public_ip
    tunnels = [
      {
        name    = "tunnel1"
        if_id   = 1
        outside = aws_vpn_connection.site.tunnel1_address
        psk     = random_password.psk["tunnel1"].result
      },
      {
        name    = "tunnel2"
        if_id   = 2
        outside = aws_vpn_connection.site.tunnel2_address
        psk     = random_password.psk["tunnel2"].result
      },
    ]
  })
}
