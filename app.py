#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os, re, sys, time, random, requests, subprocess, ctypes
from datetime import datetime, timezone, timedelta
from seleniumbase import SB

# 环境变量配置(可以直接私库在双引号里填写，多账号支持用逗号、分号或换行符分隔)
EMAIL = os.environ.get("EMAIL") or ""  # 邮箱必填，登录和通知使用
PASSWORD = os.environ.get("PASSWORD") or ""  # 主用密码登录方式, 必须填写（多账号需与 EMAIL 顺序一一对应）
TG_CHAT_ID = os.environ.get("TG_CHAT_ID") or ""  # TG chat id,不填写不通知，需和bot token一起填写生效
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN") or ""  # TG bot token

BASE_URL = "https://bot-hosting.net"


# 解析多账号配置（兼容单账号与逗号/分号/换行符分隔的多账号）
def parse_accounts(raw_emails: str, raw_passwords: str) -> list:
    # 按换行符、英文逗号或分号拆分，并过滤空白项
    emails = [e.strip() for e in re.split(r"[\r\n,;]+", raw_emails) if e.strip()]
    passwords = [p.strip() for p in re.split(r"[\r\n,;]+", raw_passwords) if p.strip()]

    if not emails or not passwords:
        print("ℹ️ 未配置 EMAIL 和 PASSWORD,脚本终止。")
        sys.exit(1)

    if len(emails) != len(passwords):
        print(f"❌ EMAIL 数量 ({len(emails)}) 与 PASSWORD 数量 ({len(passwords)}) 不一致，请检查配置。")
        sys.exit(1)

    return list(zip(emails, passwords))


ACCOUNTS = parse_accounts(EMAIL, PASSWORD)


# 邮箱脱敏（统一供控制台日志与 Telegram 消息模板使用，避免明文泄露）
def mask_email(email: str) -> str:
    if '@' in email:
        name, domain = email.split('@', 1)
        if len(name) > 4:
            return f"{name[:2]}****{name[-2:]}@{domain}"
        return f"{name}@{domain}"
    return email[:2] + '****'


# 发送tg通知
def send_telegram_message(message: str):
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("⚠️ Telegram 未配置，跳过通知")
        return
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    try:
        requests.post(url, json={"chat_id": TG_CHAT_ID, "text": message}, timeout=10)
        print("✅ Telegram 通知已发送")
    except Exception as e:
        print(f"❌ Telegram 发送失败: {e}")


# 通知格式（支持多账号进度编号与当前账号独立渲染）
def format_notification(
    status: str,
    current_email: str,
    extra: str = "",
    error: str = "",
    expiry_date: str = "",
    index: int = 1,
    total: int = 1,
) -> str:
    local_time = time.gmtime(time.time() + 8 * 3600)
    now = time.strftime("%Y-%m-%d %H:%M:%S", local_time)
    masked_email = mask_email(current_email)

    # 多账号时在标题展示 [当前序号/总账号数]，单账号保持原样
    title = f"🇫🇮 Bot-hosting 续期通知 [{index}/{total}]" if total > 1 else "🇫🇮 Bot-hosting 续期通知"

    lines = [
        title,
        "",
        f"{status}",
        f"👤 登录账户: {masked_email}",
    ]
    if expiry_date:
        lines.append(f"📅 到期时间: {expiry_date}")
    if extra:
        lines.append(extra)
    if error:
        lines.append(f"⚠️ 错误信息: {error}")
    lines.append(f"⏱️ 登录时间: {now}")
    return "\n".join(lines)


# ---------- 基础工具 ----------
def js(sb, script, default=None, errors=None):
    try:
        result = sb.execute_script(script)
        return default if result is None else result
    except Exception as e:
        if errors is not None:
            errors.append(f"execute_script: {type(e).__name__}: {e}")
        try:
            result = sb.cdp.evaluate("(function(){ " + script + " })()")
            return default if result is None else result
        except Exception as e2:
            if errors is not None:
                errors.append(f"cdp.evaluate: {type(e2).__name__}: {e2}")
            return default


# Turnstile 定位失败时的现场诊断快照
def diag_turnstile_dom(sb, errors=None):
    snap = js(sb, """
        var out = [];
        var ifr = document.querySelectorAll('iframe');
        out.push('top-doc iframes: ' + ifr.length);
        for (var i = 0; i < ifr.length; i++) {
            var r = ifr[i].getBoundingClientRect();
            out.push('iframe w=' + Math.round(r.width) + ' h=' + Math.round(r.height) + ' src=' + (ifr[i].src || '').slice(0, 90));
        }
        var ts = document.querySelectorAll('[class*="turnstile"], [id*="turnstile"], input[name="cf-turnstile-response"]');
        out.push('turnstile-ish elements: ' + ts.length);
        for (var j = 0; j < ts.length; j++) {
            var rr = ts[j].getBoundingClientRect();
            var cls = (typeof ts[j].className === 'string') ? ts[j].className : (ts[j].getAttribute('class') || '');
            out.push(' - ' + ts[j].tagName + ' class=' + cls + ' w=' + Math.round(rr.width) + ' h=' + Math.round(rr.height));
        }
        out.push('window.turnstile=' + (typeof window.turnstile) + ' readyState=' + document.readyState);
        return out.join('\\n');
    """, "")
    for line in str(snap).splitlines():
        print("   [diag] " + line)
    if errors:
        for err in errors:
            print("   [diag][exec-error] " + str(err)[:200])


#  页面注入脚本
# Turnstile token（官方 JS 接口 或 表单隐藏域），未通过时为空串
TURNSTILE_TOKEN_JS = """
try { if (window.turnstile && window.turnstile.getResponse) {
        var t = window.turnstile.getResponse(); if (t) return t; } } catch (e) {}
var el = document.querySelector('input[name="cf-turnstile-response"]');
return el ? (el.value || '') : '';
"""

TURNSTILE_EXISTS_JS = """
return document.querySelector(
    'input[name="cf-turnstile-response"], iframe[src*="challenges.cloudflare.com"], .cf-turnstile'
) !== null;
"""
TS_COORDS_JS = """
function findWidget(root) {
    var els = root.querySelectorAll(
        'iframe[src*="challenges.cloudflare.com"], .cf-turnstile, [id*="cf-chl"]');
    for (var i = 0; i < els.length; i++) {
        var r = els[i].getBoundingClientRect();
        if (r.width > 50 && r.height > 20) return els[i];
    }
    var all = root.querySelectorAll('*');
    for (var j = 0; j < all.length; j++) {
        if (all[j].shadowRoot) {
            var f = findWidget(all[j].shadowRoot);
            if (f) return f;
        }
    }
    return null;
}
function boxFromTokenInput() {
    var el = document.querySelector('input[name="cf-turnstile-response"]');
    var cur = el ? el.parentElement : null;
    for (var k = 0; k < 6 && cur; k++) {
        var r = cur.getBoundingClientRect();
        if (r.width > 100 && r.width < 600 && r.height > 30 && r.height < 140) return cur;
        cur = cur.parentElement;
    }
    return null;
}
var hit = findWidget(document) || boxFromTokenInput();
if (!hit) return null;
var hr = hit.getBoundingClientRect();
return {cx: Math.round(hr.x + 30), cy: Math.round(hr.y + hr.height / 2)};
"""


# Turnstile 脚本异步渲染，轮询等待组件出现
def wait_turnstile_present(sb, timeout=12):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if js(sb, TURNSTILE_EXISTS_JS, False):
            return True
        time.sleep(1)
    return False


def _activate_window():
    if os.name == "nt":
        return

    for cls in ["chrome", "chromium", "Chromium", "Chrome", "google-chrome"]:
        try:
            r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", cls], capture_output=True, text=True,
                               timeout=3)
            wids = [w for w in r.stdout.strip().split("\n") if w.strip()]
            if wids:
                subprocess.run(["xdotool", "windowactivate", "--sync", wids[0]], timeout=3, stderr=subprocess.DEVNULL)
                time.sleep(0.2)
                return
        except Exception:
            pass
    try:
        subprocess.run(["xdotool", "getactivewindow", "windowactivate"], timeout=3, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def _windows_mouse_click(x: int, y: int):
    try:
        user32 = ctypes.windll.user32
        user32.SetCursorPos(int(x), int(y))
        time.sleep(0.08)
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        time.sleep(0.03)
        user32.mouse_event(0x0004, 0, 0, 0, 0)
    except Exception:
        pass


def _xdotool_click(x: int, y: int):
    if os.name == "nt":
        _windows_mouse_click(x, y)
        return

    _activate_window()
    try:
        subprocess.run(["xdotool", "mousemove", "--sync", str(x), str(y)], timeout=3, stderr=subprocess.DEVNULL)
        time.sleep(0.15)
        subprocess.run(["xdotool", "click", "1"], timeout=2, stderr=subprocess.DEVNULL)
    except Exception:
        os.system(f"xdotool mousemove {x} {y} click 1 2>/dev/null")


def turnstile_token(sb) -> str:
    token = js(sb, TURNSTILE_TOKEN_JS, "")
    return token if isinstance(token, str) else ""


def _click_turnstile(sb, locate_timeout=10) -> bool:
    coords = None
    errors = []
    deadline = time.time() + locate_timeout
    while time.time() < deadline:
        coords = js(sb, TS_COORDS_JS, None, errors)
        if coords:
            break
        time.sleep(1)
    if not coords:
        print("⚠️ 无法定位 Turnstile 坐标, 打印现场诊断:")
        diag_turnstile_dom(sb, errors)
        return False

    try:
        wi = js(sb, "return '' + (window.screenX || 0) + '|' + (window.screenY || 0) + '|' +"
                    " window.outerHeight + '|' + window.innerHeight;", "")
        parts = str(wi).split("|")
        sx, sy = int(parts[0] or 0), int(parts[1] or 0)
        bar = int(parts[2] or 800) - int(parts[3] or 768)
        ax = int(coords["cx"]) + sx
        ay = int(coords["cy"]) + sy + bar
        print(f"🖱️ 底层点击 Turnstile ({ax}, {ay})")
        _xdotool_click(ax, ay)
        time.sleep(3)
        return True
    except Exception as e:
        print(f"⚠️ 底层点击失败: {e}")
        return False


def click_turnstile(sb) -> bool:
    if _click_turnstile(sb):
        return True
    coords = js(sb, TS_COORDS_JS)
    if coords:
        try:
            if hasattr(sb, "cdp") and hasattr(sb.cdp, "gui_click_x_y"):
                print(f"🖱️ 坐标点击 Turnstile ({coords['cx']},{coords['cy']})")
                sb.cdp.gui_click_x_y(int(coords["cx"]), int(coords["cy"]))
                return True
        except Exception as e:
            print(f"⚠️ 坐标点击失败: {e}")
    try:
        if hasattr(sb, "cdp") and hasattr(sb.cdp, "click_captcha"):
            print("🖱️ 兜底调用cdp点击 ...")
            sb.cdp.click_captcha()
            return True
        print("⚠️ 当前 SeleniumBase 版本无 sb.cdp.click_captcha")
    except Exception as e:
        print(f"⚠️ click_captcha 出错: {e}")
    return False


def solve_turnstile(sb, timeout=90, tag="Turnstile", first_wait=8) -> bool:
    if turnstile_token(sb):
        return True

    deadline = time.time() + timeout
    next_click = time.time() + first_wait
    clicks = 0
    while time.time() < deadline:
        if turnstile_token(sb):
            print(f"✅ {tag}已通过(已获取 token)")
            return True
        if time.time() >= next_click:
            clicks += 1
            print(f"🖱️ 第 {clicks} 次点击 Turnstile 验证框...")
            click_turnstile(sb)
            next_click = time.time() + 10 + random.uniform(0, 3)
        time.sleep(2)
    ok = bool(turnstile_token(sb))
    print(f"{'✅' if ok else '❌'} {tag}{'已通过' if ok else '未通过'}")
    return ok


def handle_turnstile(sb) -> bool:
    print("🛡️ 处理 Turnstile 验证...")
    return solve_turnstile(sb, timeout=90, tag="Turnstile", first_wait=8)


# 获取当前出口ip
def get_current_ip(proxy_server: str = "") -> str:
    proxies = None
    if proxy_server:
        proxies = {"http": proxy_server, "https": proxy_server}
    response = requests.get("https://api.ip.sb/ip", proxies=proxies, timeout=15)
    response.raise_for_status()
    return response.text.strip()


# ==============================================================================
# 【浏览器会话与本地残留清理工具（防止多账号切换串号）】
# ==============================================================================
def clear_browser_storage(sb):
    """清理当前浏览器上下文的 Cookie、localStorage、sessionStorage 与 Cache Storage"""
    try:
        sb.delete_all_cookies()
    except Exception:
        pass
    js(
        sb,
        """
        try { if (window.localStorage) window.localStorage.clear(); } catch (e) {}
        try { if (window.sessionStorage) window.sessionStorage.clear(); } catch (e) {}
        try {
            if (window.caches && caches.keys) {
                caches.keys().then(function(names) {
                    for (var i = 0; i < names.length; i++) caches.delete(names[i]);
                });
            }
        } catch (e) {}
        return true;
        """,
        False,
    )


def check_storage_residual(sb) -> tuple:
    """检查当前页面域下的 Cookie 与 WebStorage 残留数量，返回 (cookie_count, local_count, session_count)"""
    try:
        cookies = sb.get_cookies() or []
        cookie_cnt = len(cookies)
    except Exception:
        cookie_cnt = 0

    counts = js(
        sb,
        """
        var l = 0, s = 0;
        try { l = window.localStorage ? window.localStorage.length : 0; } catch (e) {}
        try { s = window.sessionStorage ? window.sessionStorage.length : 0; } catch (e) {}
        return l + '|' + s;
        """,
        "0|0",
    )
    try:
        l_str, s_str = str(counts).split("|", 1)
        local_cnt, session_cnt = int(l_str), int(s_str)
    except Exception:
        local_cnt, session_cnt = 0, 0

    return cookie_cnt, local_cnt, session_cnt


def prepare_clean_login_page(sb, tag: str, masked: str):
    """按顺序执行：访问空白页 -> 首次清理 -> 加载登录页 -> 二次清理 -> 校验无残留并打印日志 -> 最终打开登录页"""
    # 1. 先访问空白页，在打开登录页前清理
    print(f"🧹 {tag} ({masked}) 访问空白页，打开登录页前清理数据...")
    sb.open("about:blank")
    sb.sleep(0.5)
    clear_browser_storage(sb)

    # 2. 首次加载目标域名以挂载同源上下文，防止仍有残留并再次清理
    print(f"🧹 {tag} ({masked}) 首次加载登录页检查历史存储，执行再次清理...")
    sb.open(f"{BASE_URL}/login")
    sb.wait_for_ready_state_complete()
    sb.sleep(1)
    clear_browser_storage(sb)

    # 3. 再次确认清理完成、无残留，并打印校验日志
    c_cnt, l_cnt, s_cnt = check_storage_residual(sb)
    if c_cnt > 0 or l_cnt > 0 or s_cnt > 0:
        print(f"⚠️ {tag} ({masked}) 检测到仍有残留 (cookies={c_cnt}, local={l_cnt}, session={s_cnt})，执行补充清理...")
        clear_browser_storage(sb)
        c_cnt, l_cnt, s_cnt = check_storage_residual(sb)

    if c_cnt == 0 and l_cnt == 0 and s_cnt == 0:
        print(f"✅ {tag} ({masked}) 清理完成确认：无 Cookie/Storage 残留 (cookies=0, local=0, session=0)")
    else:
        print(f"⚠️ {tag} ({masked}) 清理完成，当前剩余状态 (cookies={c_cnt}, local={l_cnt}, session={s_cnt})")

    # 4. 最后再正式打开登录页
    print(f"🌐 {tag} ({masked}) 访问 {BASE_URL}/login")
    sb.open(f"{BASE_URL}/login")


# ==============================================================================
# 【时间、日期与冷却状态解析工具】
# ==============================================================================

# 英文月份映射表，用于解析 "19 Dec 2026" 格式
MONTH_MAP = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12
}

# 统一日期正则（覆盖英文月名、中文年月日、ISO横杠和斜杠）
DATE_RE = r"(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|\d{4}年\d{1,2}月\d{1,2}日|\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}/\d{1,2}/\d{4})"

# 统一冷却倒计时正则（兼容英文 "Renewal cooldown HH:MM:SS" / "Renew in HH:MM:SS" 与中文 "HH:MM:SS 后可免费续期"）
COOLDOWN_RE = re.compile(
    r"(?:(?:Renew in|Renewal cooldown)\s*(\d{1,2}:\d{2}(?::\d{2})?)|(\d{1,2}:\d{2}(?::\d{2})?)\s*后可(?:免费)?续期)",
    re.I
)


# 提取冷却倒计时字符串（供续期前后状态校验共用）
def extract_cooldown(text: str) -> str:
    if not text:
        return None
    match = COOLDOWN_RE.search(text)
    if match:
        return match.group(1) or match.group(2)
    return None


# 时间格式化（兼容 HH:MM:SS 和 MM:SS）
def format_countdown(countdown_str: str) -> str:
    try:
        parts = [int(x) for x in countdown_str.strip().split(':')]
        if len(parts) == 3:
            h, m, _ = parts
            return f"{h}h{m}min" if h > 0 else f"{m}min"
        elif len(parts) == 2:
            m, _ = parts
            return f"{m}min"
    except Exception:
        pass
    return countdown_str


# 归一化日期为 YYYY/MM/DD（兼容英文月名 "19 Dec 2026"、中文年月日、横杠及斜杠格式）
def normalize_date(date_str: str) -> str:
    clean_str = date_str.strip()

    # 1. 匹配英文日-月-年格式，例如: "19 Dec 2026"
    m_en = re.search(r"(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})", clean_str)
    if m_en:
        day = int(m_en.group(1))
        month = MONTH_MAP.get(m_en.group(2).lower())
        year = m_en.group(3)
        if month:
            return f"{year}/{month:02d}/{day:02d}"

    # 2. 匹配中文年月日格式，例如: "2026年12月20日"
    m_cn = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", clean_str)
    if m_cn:
        return f"{m_cn.group(1)}/{int(m_cn.group(2)):02d}/{int(m_cn.group(3)):02d}"

    # 3. 匹配斜杠或横杠分隔的数字日期
    parts = clean_str.replace('-', '/').split('/')
    if len(parts) == 3:
        if len(parts[2]) == 4:  # MM/DD/YYYY -> YYYY/MM/DD
            return f"{parts[2]}/{int(parts[0]):02d}/{int(parts[1]):02d}"
        if len(parts[0]) == 4:  # YYYY/MM/DD -> 补零对齐
            return f"{parts[0]}/{int(parts[1]):02d}/{int(parts[2]):02d}"

    return clean_str


# 获取过期日期（优先匹配可见到期提示文本，其次从页面内嵌 JSON 提取并校准时区）
def extract_expiry_date(page_source: str) -> str:
    # 1. 优先匹配带明确前缀的中英文可见文本，与网页视觉展示保持一致
    patterns = [
        r"(?:Expires|Next billing date|Renews on)\s*[:\-]?\s*" + DATE_RE,
        r"(?:到期时间|到期日期|下次账单日期|到期于)\s*[：:]?\s*" + DATE_RE,
    ]
    for pattern in patterns:
        match = re.search(pattern, page_source, re.I)
        if match:
            return normalize_date(match.group(1))

    # 2. 兜底匹配 SvelteKit 注入的精确到期 UTC 字段（如 freeRenewalDueAt:"2026-12-20T01:27:10.950Z"）
    m_iso = re.search(r'freeRenewalDueAt\s*:\s*["\'](\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})', page_source)
    if m_iso:
        try:
            dt_utc = datetime.strptime(m_iso.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
            dt_cst = dt_utc.astimezone(timezone(timedelta(hours=8)))
            return dt_cst.strftime("%Y/%m/%d")
        except Exception:
            return normalize_date(m_iso.group(1)[:10])

    return None


# 优先从 DOM 元素精准提取到期日期（兼容英文 span.st-meta 与中文 .meta p）
def get_expiry_from_dom(sb) -> str:
    for selector in ['span.st-meta', '.st-meta', '[class*="st-meta"]', '.st-tx', '.meta p']:
        try:
            elements = sb.find_elements(selector)
            for el in elements:
                text = el.text.strip()
                if not text:
                    continue
                match = re.search(DATE_RE, text, re.I)
                if match:
                    return normalize_date(match.group(1))
        except Exception:
            pass
    return None


# 扫描账单页外部续期按钮或冷却倒计时状态
def detect_renew_button_or_cooldown(sb):
    # 全部使用标准 CSS 选择器，覆盖英文版 (.st-r / btn-primary) 与中文版 (.actions / primary)
    possible_selectors = [
        '.st-r button',
        '.actions button',
        'button.btn-primary',
        'button.primary',
        'button',
    ]
    for selector in possible_selectors:
        try:
            elements = sb.find_elements(selector)
            for el in elements:
                if not el.is_displayed():
                    continue
                button_text = el.text.strip()
                if not button_text:
                    continue

                # 1. 检查是否处于冷却倒计时中（按钮通常为 disabled）
                cd = extract_cooldown(button_text)
                if cd:
                    return None, cd, button_text

                # 2. 检查是否为可点击的续期按钮（排除已禁用或取消/账单等无关按钮）
                if (
                    ("Renew" in button_text or "免费续期" in button_text)
                    and not any(k in button_text for k in ("Invoice", "Cancel", "账单", "取消"))
                    and el.is_enabled()
                ):
                    # 通过 JS 注入唯一属性标记，确保后续 sb.click 100% 命中该元素
                    sb.execute_script("arguments[0].setAttribute('data-target-renew', '1');", el)
                    return 'button[data-target-renew="1"]', None, button_text
        except Exception:
            pass
    return None, None, ""


# ==============================================================================
# 单账号独立执行流程（每个账号独占一个 SB 浏览器会话，彻底隔离登录态）
# ==============================================================================
def process_single_account(
    email: str,
    password: str,
    sb_kwargs: dict,
    is_proxy: bool,
    proxy_server: str,
    index: int,
    total: int,
):
    masked = mask_email(email)
    tag = f"[{index}/{total}]"

    print("-" * 40)
    print(f"👤 {tag} 正在登录 {masked} 账号...")
    print("-" * 40)

    with SB(**sb_kwargs) as sb:
        try:
            ip = get_current_ip(proxy_server if is_proxy else "")
            print(f"📍 {tag} ({masked}) 当前出口IP: {ip}")
        except Exception as e:
            print(f"⚠️ {tag} ({masked}) 获取出口 IP 失败: {e}")

        login_ok = False

        # 账号密码登录（密码不过期，唯一登录方式；整段兜异常，失败只标记 login_ok=False 走统一失败通知）
        if email and password:
            print(f"🚀 {tag} ({masked}) 启动浏览器...")
            try:
                # 先访问空白页 -> 清理 -> 首次加载登录页 -> 再次清理 -> 确认无残留并打印日志 -> 最终打开登录页
                prepare_clean_login_page(sb, tag, masked)
                sb.wait_for_ready_state_complete()
                sb.sleep(3)
                sb.click('button[type="submit"]')  # 点击 Continue with email 按钮
                sb.sleep(12)  # 等待页面加载
                print(f"📧 {tag} ({masked}) 填写邮箱...")
                sb.input('input[type="email"]', email)
                sb.sleep(1)
                print(f"🔑 {tag} ({masked}) 填写密码...")
                sb.input('input[type="password"]', password)
                sb.sleep(3)

                if wait_turnstile_present(sb):
                    if not handle_turnstile(sb):
                        print(f"❌ {tag} ({masked}) 登录界面的 Turnstile 验证失败，尝试兜底点击...")
                        try:
                            sb.cdp.click_captcha()  # 再次尝试点击 Turnstile 验证
                            sb.sleep(4)
                        except Exception as e:
                            print(f"⚠️ {tag} ({masked}) 兜底点击失败: {e}")
                        # sb.save_screenshot("turnstile_failed.png")
                else:
                    print(f"ℹ️ {tag} ({masked}) 未检测到 Turnstile")
                sb.sleep(1)
                sb.click('button[type="submit"]')  # 点击登录按钮
                print(f"🖱️ {tag} ({masked}) 提交登录按钮")
                sb.sleep(6)  # 等待页面加载
                sb.wait_for_ready_state_complete()
                sb.open(f"{BASE_URL}/dash/billings")
                sb.wait_for_ready_state_complete()
                sb.sleep(3)
                current_url = sb.get_current_url()
                current_title = sb.get_title()
                print(f"📝 {tag} ({masked}) 当前URL: {current_url}, Title: {current_title}")

                if "/dash/billings" in current_url and "/login" not in current_url and "error=" not in current_url:
                    login_ok = True
                    print(f"✅ {tag} ({masked}) Password 登录成功,当前已到达账单页")
                else:
                    print(f"❌ {tag} ({masked}) Password 登录后仍未到达账单页，当前URL: {current_url}")
            except Exception as e:
                print(f"❌ {tag} ({masked}) Password 登录过程异常: {type(e).__name__}: {str(e)[:150]}")

        if not login_ok:
            send_telegram_message(
                format_notification("❌ 登录失败", email, error="Password 登录失败", index=index, total=total)
            )
            return

        # 提取当前到期日期（优先读可见 DOM 文本，再结合源码做正则与 JSON 兜底）
        print(f"🔍 {tag} 正在检查 {masked} 账号的续期时间...")
        sb.sleep(3)
        try:
            page_text = sb.get_page_text()
            page_source = page_text + "\n" + sb.get_page_source()
        except Exception:
            page_text = ""
            page_source = sb.get_page_source()

        current_expiry = get_expiry_from_dom(sb) or extract_expiry_date(page_source)
        if current_expiry:
            print(f"📅 {tag} ({masked}) 当前到期日期: {current_expiry}")
        else:
            print(f"⚠️ {tag} ({masked}) 未能提取当前到期日期")

        # 寻找外部续期按钮或冷却倒计时
        outer_renew_selector, countdown_text, btn_raw_text = detect_renew_button_or_cooldown(sb)
        if countdown_text:
            print(f"⏳ {tag} ({masked}) 续期冷却中, 未到续期时间: '{btn_raw_text}'")
        elif outer_renew_selector:
            print(f"✅ {tag} ({masked}) 续期按钮可用: '{btn_raw_text}'")

        # 点击外部续期按钮等待弹窗
        if outer_renew_selector:
            print(f"🔄 {tag} ({masked}) 点击外部续期按钮，等待验证窗口...")
            try:
                sb.sleep(2)
                sb.click(outer_renew_selector)
                sb.sleep(15)  # 等待模态框加载，可能因网络因素加载慢
            except Exception as e:
                print(f"❌ {tag} ({masked}) 点击外部按钮失败: {e}")
                send_telegram_message(
                    format_notification("❌ 续期失败", email, error="点击外部续期按钮出错", index=index, total=total)
                )
                return

            # 处理弹窗中的 Turnstile
            turnstile_passed = True  # 未检测到 Turnstile 时视为无需验证
            if wait_turnstile_present(sb):
                turnstile_passed = handle_turnstile(sb)
                if not turnstile_passed:
                    print(f"❌ {tag} ({masked}) Turnstile 验证失败，尝试兜底点击...")
                    try:
                        sb.cdp.click_captcha()  # 再次尝试点击 Turnstile 验证
                        sb.sleep(4)
                        turnstile_passed = bool(turnstile_token(sb))
                    except Exception as e:
                        print(f"⚠️ {tag} ({masked}) 兜底点击失败: {e}")
                    # sb.save_screenshot("turnstile_failed.png")
            else:
                print(f"ℹ️ {tag} ({masked}) 未检测到 Turnstile")

            if not turnstile_passed:
                print(f"❌ {tag} ({masked}) Turnstile 验证最终未通过，当前账号退出")
                send_telegram_message(
                    format_notification("❌ 续期失败", email, error="Turnstile 验证未通过", index=index, total=total)
                )
                return

            # 点击弹窗内的确认续期按钮（兼容中英文按钮文字及 btn-primary / primary 两种类名）
            print(f"⏳ {tag} ({masked}) 等待弹窗内续期按钮可用并点击...")
            time.sleep(5)

            modal_button_clicked = False
            modal_selectors = [
                'div[role="dialog"] button.btn-primary',
                'div[role="dialog"] button.primary',
            ]
            for m_sel in modal_selectors:
                try:
                    if sb.is_element_visible(m_sel):
                        sb.click(m_sel, timeout=8)
                        modal_button_clicked = True
                        print(f"✅ {tag} ({masked}) 已点击弹窗续期按钮 ({m_sel})")
                        break
                except Exception:
                    pass

            # 兜底：若类名不匹配，遍历对话框内可见且可点击的按钮，匹配 "Renew" 或 "续期" 文案
            if not modal_button_clicked:
                try:
                    dialog_btns = sb.find_elements('div[role="dialog"] button')
                    for btn in dialog_btns:
                        if btn.is_displayed() and btn.is_enabled():
                            b_txt = btn.text.strip()
                            if "Renew" in b_txt or "续期" in b_txt:
                                btn.click()
                                modal_button_clicked = True
                                print(f"✅ {tag} ({masked}) 已通过文本兜底点击弹窗续期按钮: '{b_txt}'")
                                break
                except Exception as e:
                    print(f"⚠️ {tag} ({masked}) 弹窗按钮兜底扫描异常: {e}")

            if not modal_button_clicked:
                print(f"❌ {tag} ({masked}) 未能找到或点击弹窗内的确认续期按钮，终止后续刷新")
                send_telegram_message(
                    format_notification(
                        "❌ 续期失败",
                        email,
                        error="未找到或无法点击弹窗确认续期按钮",
                        expiry_date=current_expiry or "（未获取到）",
                        index=index,
                        total=total,
                    )
                )
                return

            sb.sleep(5)
            sb.refresh()
            print(f"⏳ {tag} ({masked}) 等待新的过期时间...")
            sb.wait_for_ready_state_complete()
            sb.sleep(3)

            # 提取新的到期日期和倒计时（复用统一的中英文解析逻辑）
            try:
                new_page_text = sb.get_page_text()
                new_page_source = new_page_text + "\n" + sb.get_page_source()
            except Exception:
                new_page_text = ""
                new_page_source = sb.get_page_source()

            new_expiry = get_expiry_from_dom(sb) or extract_expiry_date(new_page_source)
            _, new_countdown, _ = detect_renew_button_or_cooldown(sb)
            if not new_countdown:
                new_countdown = extract_cooldown(new_page_text or new_page_source)

            if new_countdown:
                print(f"✅ {tag} ({masked}) 续期成功！新的倒计时: {new_countdown}")
                if new_expiry:
                    print(f"📅 {tag} ({masked}) 新的到期日期: {new_expiry}")
                send_telegram_message(
                    format_notification(
                        "✅ 续期成功",
                        email,
                        extra=f"⏱️ 可续期时间: {format_countdown(new_countdown)}后",
                        expiry_date=new_expiry or "（未获取到）",
                        index=index,
                        total=total,
                    )
                )
            else:
                if new_expiry and new_expiry != current_expiry:
                    print(f"✅ {tag} ({masked}) 续期成功，到期日期已更新为: {new_expiry}")
                    send_telegram_message(
                        format_notification(
                            "✅ 续期成功",
                            email,
                            extra="到期日期已更新",
                            expiry_date=new_expiry,
                            index=index,
                            total=total,
                        )
                    )
                else:
                    print(f"⚠️ {tag} ({masked}) 续期结果未知，到期日期未变化，请手动检查")
                    send_telegram_message(
                        format_notification(
                            "⚠️ 续期可能未成功",
                            email,
                            extra="请登录后台检查",
                            expiry_date=current_expiry or "（未获取到）",
                            index=index,
                            total=total,
                        )
                    )

        else:
            if countdown_text:
                friendly = format_countdown(countdown_text)
                print(f"⏳ {tag} ({masked}) 未到续期时间，倒计时: {countdown_text} ({friendly})")
                send_telegram_message(
                    format_notification(
                        "⏳ 未到续期时间",
                        email,
                        extra=f"⏱️ 可续期时间: {friendly}后",
                        expiry_date=current_expiry or "（未获取到）",
                        index=index,
                        total=total,
                    )
                )
            else:
                print(f"ℹ️ {tag} ({masked}) 未找到续期按钮或倒计时，状态未知")
                send_telegram_message(
                    format_notification(
                        "ℹ️ 未找到续期按钮或倒计时，状态未知",
                        email,
                        extra="当前状态未知，请手动检查",
                        expiry_date=current_expiry or "（未获取到）",
                        index=index,
                        total=total,
                    )
                )


# 主流程（支持单账号及多账号循环，每账号独立浏览器进程）
def main():
    total = len(ACCOUNTS)
    print("#" * 30)
    print("   Bot-hosting 自动续期")
    if total > 0:
        print(f"📋 检测到 {total} 个账号")
    print("#" * 30)

    IS_PROXY = os.environ.get("IS_PROXY", "false").lower() == "true"
    PROXY_SERVER = os.environ.get("PROXY_SERVER", "").strip() or "http://127.0.0.1:1080"
    HEADLESS = os.environ.get("HEADLESS", "false").lower() == "true"

    sb_kwargs = {"uc": True, "headless": HEADLESS, "locale_code": "en-US"}

    if IS_PROXY:
        print(f"🔗 挂载代理: {PROXY_SERVER}")
        sb_kwargs["proxy"] = PROXY_SERVER
    else:
        print("🍭 未使用代理，直连访问")

    for idx, (email, password) in enumerate(ACCOUNTS, start=1):
        masked = mask_email(email)
        try:
            # 传入浅拷贝，防止内部意外修改共用配置字典
            process_single_account(
                email=email,
                password=password,
                sb_kwargs=dict(sb_kwargs),
                is_proxy=IS_PROXY,
                proxy_server=PROXY_SERVER,
                index=idx,
                total=total,
            )
        except Exception as e:
            # 单个账号发生未捕获异常时独立通知并继续执行后续账号，互不影响
            print(f"❌ [{idx}/{total}] ({masked}) 账户执行发生未捕获异常: {type(e).__name__}: {str(e)[:150]}")
            send_telegram_message(
                format_notification(
                    "❌ 脚本异常",
                    email,
                    error=f"{type(e).__name__}: {str(e)[:120]}",
                    index=idx,
                    total=total,
                )
            )

        # 多账号切换时加入随机等待（60~120 秒），降低高频登录触发风控的概率
        if idx < total:
            wait_sec = random.uniform(60, 120)
            print(f"⏳ [{idx}/{total}] ({masked}) 处理完成，等待 {wait_sec:.1f} 秒后切换下一个账户...")
            time.sleep(wait_sec)

    print("🏁 所有账户执行完毕")


if __name__ == "__main__":
    main()
