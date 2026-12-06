# 消し忘れに気づくための予算。
#
# 本書の構成は時間で課金され、すべて作ったまま1日置くと 9.5 USD ほどになる。
# 1日の利用額が上限を超えたら、メールで知らせる。
#
# ほかの章とは別のディレクトリ（別の state）に置いている。実習の構成を
# terraform destroy で消しても、この予算は残る。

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

variable "alert_email" {
  description = "通知を受け取るメールアドレス"
  type        = string
}

variable "daily_limit_usd" {
  description = "1日の利用額の上限（USD）。1回の実習は 1〜2 USD に収まる"
  type        = number
  default     = 3
}

resource "aws_budgets_budget" "daily" {
  name         = "raspi-lab-daily"
  budget_type  = "COST"
  limit_amount = tostring(var.daily_limit_usd)
  limit_unit   = "USD"
  time_unit    = "DAILY"

  # 新しいアカウントにはクレジットが付く。クレジットを引いた後の金額で数えると、
  # クレジットが残っているあいだは 0 USD のままになり、通知が届かない。
  cost_types {
    include_credit = false
    include_refund = false
  }

  # 予測での通知は、利用の実績が数週間たまるまで働かない。実績で通知する。
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }
}
