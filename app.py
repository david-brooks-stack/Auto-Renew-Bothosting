
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Bot-hosting Telegram 通知程序

功能：
1. 通过 GitHub Secrets 读取 Telegram 配置
2. 发送续期检查提醒
3. 验证 Telegram API 实际返回结果
4. 使用北京时间
5. 异常处理和敏感信息保护

注意：
本程序不自动登录、不绕过 Turnstile、不自动执行续期。
"""

import os
import sys
import time
import requests

from datetime import datetime, timezone, timedelta


# ============================================================
# 一、环境变量配置
# ============================================================

TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()

# 可选：自定义通知内容
NOTICE_STATUS = os.environ.get(
    "NOTICE_STATUS",
    "⏰ Bot-hosting 续期检查提醒"
).strip()

NOTICE_EXTRA = os.environ.get(
    "NOTICE_EXTRA",
    "请登录 Bot-hosting 官方后台检查续期状态，并在允许续期时手动完成续期。"
).strip()

EXPIRY_DATE = os.environ.get(
    "EXPIRY_DATE",
    ""
).strip()

BASE_URL = "https://api.telegram.org"

# 北京时区
BEIJING_TZ = timezone(timedelta(hours=8))


# ============================================================
# 二、获取北京时间
# ============================================================

def get_beijing_time():
    """获取北京时间"""

    return datetime.now(BEIJING_TZ).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


# ============================================================
# 三、格式化 Telegram 通知
# ============================================================

def format_notification(
    status: str,
    extra: str = "",
    expiry_date: str = ""
) -> str:

    lines = [
        "🇫🇮 Bot-hosting 续期通知",
        "",
        status,
    ]

    if expiry_date:
        lines.append(f"📅 到期时间：{expiry_date}")

    if extra:
        lines.append("")
        lines.append(extra)

    lines.extend([
        "",
        f"⏱️ 检查时间：{get_beijing_time()}",
    ])

    return "\n".join(lines)


# ============================================================
# 四、发送 Telegram 消息
# ============================================================

def send_telegram_message(message: str) -> bool:

    if not TG_BOT_TOKEN:
        print("❌ 未配置 TG_BOT_TOKEN")
        return False

    if not TG_CHAT_ID:
        print("❌ 未配置 TG_CHAT_ID")
        return False

    url = (
        f"{BASE_URL}/bot{TG_BOT_TOKEN}/sendMessage"
    )

    payload = {
        "chat_id": TG_CHAT_ID,
        "text": message,
    }

    try:

        print("📨 正在发送 Telegram 通知...")

        response = requests.post(
            url,
            json=payload,
            timeout=15
        )

        # 检查 HTTP 状态码
        response.raise_for_status()

        # 解析 Telegram API 返回值
        result = response.json()

        # 检查 Telegram API 是否真正接受消息
        if result.get("ok") is not True:

            description = result.get(
                "description",
                "未知错误"
            )

            print(
                f"❌ Telegram API 发送失败：{description}"
            )

            return False

        # 获取消息 ID
        message_info = result.get("result", {})

        message_id = message_info.get(
            "message_id",
            "未知"
        )

        chat_id = message_info.get(
            "chat", {}
        ).get("id", "未知")

        print("✅ Telegram 消息发送成功")
        print(f"📌 Message ID：{message_id}")
        print(f"📌 Chat ID：{chat_id}")

        return True

    except requests.exceptions.Timeout:

        print("❌ Telegram 请求超时")
        return False

    except requests.exceptions.HTTPError as e:

        print(
            f"❌ Telegram HTTP 请求失败：{e.response.status_code}"
        )

        return False

    except requests.exceptions.RequestException as e:

        print(
            f"❌ Telegram 网络请求异常：{type(e).__name__}"
        )

        return False

    except ValueError:

        print("❌ Telegram 返回数据不是有效 JSON")
        return False

    except Exception as e:

        print(
            f"❌ Telegram 发送异常：{type(e).__name__}: {e}"
        )

        return False


# ============================================================
# 五、检查 Telegram Bot Token
# ============================================================

def check_telegram_bot() -> bool:

    if not TG_BOT_TOKEN:
        print("❌ TG_BOT_TOKEN 未配置")
        return False

    url = (
        f"{BASE_URL}/bot{TG_BOT_TOKEN}/getMe"
    )

    try:

        response = requests.get(
            url,
            timeout=15
        )

        response.raise_for_status()

        result = response.json()

        if result.get("ok") is not True:

            print("❌ Telegram Bot Token 验证失败")
            return False

        bot_info = result.get("result", {})

        print("✅ Telegram Bot Token 验证成功")
        print(
            f"🤖 Bot Username：@{bot_info.get('username', 'unknown')}"
        )

        return True

    except Exception as e:

        print(
            f"❌ Telegram Bot 验证异常：{type(e).__name__}"
        )

        return False


# ============================================================
# 六、主程序
# ============================================================

def main():

    print("=" * 45)
    print("       Bot-hosting Telegram 通知")
    print("=" * 45)

    print(f"⏱️ 北京时间：{get_beijing_time()}")

    # 检查环境变量
    if not TG_BOT_TOKEN or not TG_CHAT_ID:

        print("❌ Telegram 配置不完整")
        print("请检查 GitHub Actions Secrets")
        sys.exit(1)

    # 验证 Bot Token
    if not check_telegram_bot():

        sys.exit(1)

    # 生成通知内容
    message = format_notification(
        status=NOTICE_STATUS,
        extra=NOTICE_EXTRA,
        expiry_date=EXPIRY_DATE
    )

    print("\n📋 通知内容：")
    print(message)

    # 发送消息
    success = send_telegram_message(message)

    print("\n" + "=" * 45)

    if success:

        print("🏁 Telegram 通知任务执行成功")

        sys.exit(0)

    else:

        print("❌ Telegram 通知任务执行失败")

        sys.exit(1)


# ============================================================
# 七、程序入口
# ============================================================

if __name__ == "__main__":

    main()
