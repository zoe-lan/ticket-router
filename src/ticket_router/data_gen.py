"""Synthetic data: ticket text, ticket streams, out-of-office calendars.

All data is invented. No real customer, product or company data is used.

Why synthetic data is fine here: the goal of v1 is to compare assignment STRATEGIES
under identical conditions, not to predict a real team's numbers. The text templates
are deliberately simple; v2 evaluates classifiers on a separate, hand-written set
(data/eval/labeled_tickets.jsonl) because template text is too easy.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

import numpy as np

from .config import SimConfig
from .models import Engineer, Ticket
from .taxonomy import CATEGORY_CODES, MINUTES_PER_DAY

# ---------------------------------------------------------------- text templates
_SLOTS = {
    "en": {
        "app": ["the admin portal", "the web app", "the desktop client", "the mobile app"],
        "who": ["our finance team", "a new hire", "several users", "our director", "one user"],
        "time": ["this morning", "yesterday", "last Friday", "the latest update"],
        "tried": ["clearing the browser cache", "restarting the device", "using another browser", "reinstalling the client"],
        "open": ["Hi team,", "Hello,", "Hi support,", ""],
        "close": ["Please help.", "This is blocking our work.", "Thanks.", "Can someone look at this today?", ""],
    },
    "zh": {
        "app": ["管理后台", "网页版", "桌面客户端", "手机 App"],
        "who": ["财务部同事", "新员工", "好几个用户", "我们领导", "一位用户"],
        "time": ["今天早上", "昨天", "上周五", "这次更新之后"],
        "tried": ["清了浏览器缓存", "重启了电脑", "换了浏览器", "重新安装了客户端"],
        "open": ["你好，", "您好，", "支持团队你好，", ""],
        "close": ["麻烦尽快处理。", "现在影响工作了。", "谢谢。", "今天能帮忙看一下吗？", ""],
    },
}

_TEMPLATES: dict[str, dict[str, dict[str, list[str]]]] = {
    "identity_access": {
        "en": {
            "title": ["Cannot sign in to {app}", "Account locked after password reset", "MFA prompt keeps looping",
                      "Access denied for {who}", "SSO login fails for new employee"],
            "body": ["{who} cannot log in to {app} since {time}.", "After a password reset the account got locked.",
                     "Every login asks for the verification code again and goes back to the sign-in page.",
                     "The new employee cannot get in with single sign-on.",
                     "Opening {app} shows 'you do not have permission to access this resource'."],
            "error": ["Error AUTH-401: invalid credentials.", "Message: account is locked.", "MFA verification failed.", ""],
        },
        "zh": {
            "title": ["无法登录{app}", "重置密码后账号被锁", "多重验证一直循环", "{who}提示没有访问权限", "新员工单点登录失败"],
            "body": ["{who}从{time}开始登录不了{app}。", "重置密码以后账号被锁定了。", "每次登录都要输入验证码，输完又跳回登录页。",
                     "新入职的同事用单点登录进不去系统。", "打开{app}提示没有权限访问这个资源。"],
            "error": ["报错 AUTH-401：凭据无效。", "提示：账号已锁定。", "多重验证失败。", ""],
        },
    },
    "email_delivery": {
        "en": {
            "title": ["Emails not being received", "Outgoing mail bounced", "Customer emails going to spam",
                      "Shared mailbox not getting messages", "Calendar invites not arriving"],
            "body": ["{who} has not received any external email since {time}.", "Every message we send to a partner bounces back.",
                     "Our replies to customers end up in their junk folder.", "The shared support mailbox stopped receiving new mail.",
                     "Meeting invitations sent from {app} never reach the attendees."],
            "error": ["Bounce code 550 5.1.1 recipient rejected.", "NDR: message could not be delivered.", ""],
        },
        "zh": {
            "title": ["收不到邮件", "发出的邮件被退回", "客户说我们的邮件进了垃圾箱", "共享邮箱收不到新邮件", "会议邀请发不出去"],
            "body": ["{who}从{time}开始收不到外部邮件。", "发给合作方的邮件全部被退信。", "我们回复客户的邮件都进了对方的垃圾邮件。",
                     "共享的客服邮箱不再收到新邮件。", "从{app}发出的会议邀请参会人都没收到。"],
            "error": ["退信代码 550 5.1.1。", "提示邮件无法投递。", ""],
        },
    },
    "network_connectivity": {
        "en": {
            "title": ["VPN keeps disconnecting", "Cannot reach the service from office network", "DNS lookup failing",
                      "Connection timeout through proxy", "TLS handshake error"],
            "body": ["The VPN drops every few minutes since {time}.", "From the office network the service is unreachable, from home it works.",
                     "The domain does not resolve for {who}.", "Requests time out when going through the company proxy.",
                     "The client reports a certificate / TLS handshake failure."],
            "error": ["ERR_CONNECTION_TIMED_OUT", "DNS_PROBE_FINISHED_NXDOMAIN", "SSL handshake failed.", ""],
        },
        "zh": {
            "title": ["VPN 老是断开", "公司网络访问不了服务", "域名解析失败", "走代理连接超时", "证书握手报错"],
            "body": ["从{time}开始 VPN 每隔几分钟就断一次。", "公司网络下访问不了，在家里却可以。", "{who}那边域名解析不出来。",
                     "通过公司代理访问时请求一直超时。", "客户端提示证书握手失败。"],
            "error": ["ERR_CONNECTION_TIMED_OUT", "DNS 解析失败", "SSL 握手失败。", ""],
        },
    },
    "file_sync_storage": {
        "en": {
            "title": ["Files not syncing", "Sync conflict copies everywhere", "Deleted folder needs restore",
                      "Storage quota full", "Sharing link not working"],
            "body": ["Files saved on the laptop do not show up on other devices since {time}.", "We keep getting duplicate 'conflict' copies of documents.",
                     "{who} deleted a project folder by mistake and needs it back.", "The storage says it is full and new files cannot be uploaded.",
                     "The sharing link we sent to a partner says the file is not found."],
            "error": ["Sync status: stuck at 'processing changes'.", "Error: quota exceeded.", ""],
        },
        "zh": {
            "title": ["文件不同步", "到处都是冲突副本", "误删文件夹需要恢复", "存储空间满了", "共享链接打不开"],
            "body": ["从{time}开始电脑上保存的文件在其他设备上看不到。", "文档总是出现重复的冲突副本。", "{who}误删了项目文件夹，需要找回来。",
                     "提示存储空间已满，新文件上传不了。", "发给合作方的共享链接提示文件不存在。"],
            "error": ["同步状态一直卡在处理中。", "报错：超出配额。", ""],
        },
    },
    "billing_license": {
        "en": {
            "title": ["Charged twice this month", "Need a refund", "Invoice address is wrong",
                      "Not enough licenses for new hires", "Want to upgrade our plan"],
            "body": ["Our card was charged twice for the same subscription.", "We cancelled last week and would like a refund.",
                     "The company name on the invoice is wrong.", "We hired five people and have no free license seats.",
                     "We want to move to the next plan before renewal."],
            "error": ["Invoice INV-20931.", ""],
        },
        "zh": {
            "title": ["这个月被扣了两次费", "申请退款", "发票抬头写错了", "新员工没有许可证可分配", "想升级套餐"],
            "body": ["同一个订阅被扣了两次款。", "上周已经取消订阅，想申请退款。", "发票上的公司名称写错了。",
                     "新招了五个人，许可证不够分配。", "想在续费前升级到更高的套餐。"],
            "error": ["发票号 INV-20931。", ""],
        },
    },
    "performance_crash": {
        "en": {
            "title": ["App crashes on startup", "Client freezes when opening large files", "Very slow after update",
                      "High CPU usage", "App not responding"],
            "body": ["{app} crashes right after launch since {time}.", "The client freezes for minutes when opening a big document.",
                     "Since {time} everything in {app} is extremely slow.", "The app uses 90% CPU even when idle.",
                     "The window turns white and shows 'not responding'."],
            "error": ["Crash log attached: exception 0xC0000005.", "Memory usage above 4 GB.", ""],
        },
        "zh": {
            "title": ["软件一打开就崩溃", "打开大文件时客户端卡死", "更新后非常慢", "CPU 占用很高", "程序无响应"],
            "body": ["从{time}开始{app}一启动就闪退。", "打开大文档时客户端会卡住好几分钟。", "{time}以后{app}用起来特别慢。",
                     "什么都不做 CPU 也占到 90%。", "窗口变白，提示程序未响应。"],
            "error": ["附上崩溃日志：异常 0xC0000005。", "内存占用超过 4 GB。", ""],
        },
    },
    "data_database": {
        "en": {
            "title": ["Query is extremely slow", "Data import failed", "Report numbers are wrong",
                      "Need to restore database backup", "Migration script error"],
            "body": ["A query that took seconds now takes ten minutes.", "Importing the CSV fails halfway through.",
                     "The monthly report shows totals that do not match the source data.",
                     "{who} needs yesterday's backup restored.", "The schema migration stops with an error."],
            "error": ["Error: deadlock detected.", "Error: duplicate key value violates unique constraint.", ""],
        },
        "zh": {
            "title": ["查询特别慢", "数据导入失败", "报表数字不对", "需要恢复数据库备份", "迁移脚本报错"],
            "body": ["原来几秒的查询现在要十分钟。", "导入 CSV 到一半就失败了。", "月度报表的合计和源数据对不上。",
                     "{who}需要恢复昨天的备份。", "数据库结构迁移时报错停止。"],
            "error": ["报错：检测到死锁。", "报错：唯一键冲突。", ""],
        },
    },
    "api_integration": {
        "en": {
            "title": ["API returns 401", "Webhook not firing", "Getting 429 rate limit errors",
                      "Connector to CRM failing", "SDK call returns 500"],
            "body": ["Our integration gets 401 Unauthorized on every API call since {time}.", "The webhook endpoint stopped receiving events.",
                     "We are hitting rate limits during the nightly sync.", "The connector to our CRM fails every run.",
                     "The SDK method returns HTTP 500 for valid requests."],
            "error": ["HTTP 401", "HTTP 429 Too Many Requests", "HTTP 500 Internal Server Error", ""],
        },
        "zh": {
            "title": ["接口返回 401", "Webhook 不触发了", "一直报 429 限流", "和 CRM 的连接器失败", "SDK 调用返回 500"],
            "body": ["从{time}开始我们的集成每次调用接口都返回 401。", "Webhook 接收端收不到事件了。", "夜间同步时触发了限流。",
                     "和 CRM 的连接器每次运行都失败。", "SDK 方法对正常请求也返回 500。"],
            "error": ["HTTP 401", "HTTP 429", "HTTP 500", ""],
        },
    },
}


def generate_text(category: str, language: str, rng: random.Random) -> tuple[str, str]:
    """Return (title, body) for a ticket of the given category and language."""
    t = _TEMPLATES[category][language]
    s = _SLOTS[language]
    fill = {k: rng.choice(v) for k, v in s.items() if k not in ("open", "close")}
    title = rng.choice(t["title"]).format(**fill)
    sep = "" if language == "zh" else " "
    tried = (f"We already tried {fill['tried']}." if language == "en" else f"已经试过{fill['tried']}。")
    parts = [rng.choice(s["open"]), rng.choice(t["body"]).format(**fill), rng.choice(t["error"])]
    if rng.random() < 0.5:
        parts.append(tried)
    parts.append(rng.choice(s["close"]))
    body = sep.join(p for p in parts if p)
    return title, body


# ---------------------------------------------------------------- ticket streams
@dataclass
class SimTicket:
    """A ticket plus the random numbers that decide what will happen to it.

    The numbers are drawn ONCE per ticket, so every strategy faces exactly the same
    tickets and the same luck ("common random numbers"). Differences in the results
    then come from the strategy, not from noise.
    """

    ticket: Ticket
    duration_noise: float
    escalation_draws: list[float] = field(default_factory=list)
    escalation_fractions: list[float] = field(default_factory=list)


def _weighted_choice(rng: random.Random, mix: dict[str, float]) -> str:
    keys, weights = zip(*mix.items())
    return rng.choices(keys, weights=weights, k=1)[0]


def generate_tickets(cfg: SimConfig, seed: int) -> list[SimTicket]:
    rng = random.Random(seed)
    np_rng = np.random.default_rng(seed)
    # v3 realism uses its OWN random stream, so turning it on or off never changes
    # the v1 ticket stream (same arrivals, categories, complexity).
    real = random.Random(seed * 1_000_003 + 11)
    horizon = cfg.days * MINUTES_PER_DAY
    rate = cfg.tickets_per_day / MINUTES_PER_DAY  # arrivals per working minute (Poisson process)

    ranks = np.arange(1, cfg.n_customers + 1)
    customer_p = 1.0 / ranks**cfg.customer_zipf
    customer_p /= customer_p.sum()

    out: list[SimTicket] = []
    t = 0.0
    i = 0
    while True:
        t += rng.expovariate(rate)
        if t >= horizon:
            break
        i += 1
        cat = _weighted_choice(rng, cfg.category_mix)
        lang = _weighted_choice(rng, cfg.language_mix)
        sev = _weighted_choice(rng, cfg.severity_mix)
        title, body = generate_text(cat, lang, rng)
        ticket = Ticket(
            id=f"T{i:05d}",
            created_at=t,
            title=title,
            body=body,
            language=lang,
            severity=sev,
            customer_id=f"C{int(np_rng.choice(ranks, p=customer_p)):03d}",
            category=cat,  # v1 assumes correct categorisation; v2 replaces this
            true_category=cat,
            complexity=float(np_rng.lognormal(0.0, cfg.complexity_sigma)),
        )
        _add_realism(ticket, cfg, real)
        out.append(
            SimTicket(
                ticket=ticket,
                duration_noise=float(np_rng.lognormal(0.0, cfg.noise_sigma)),
                escalation_draws=[rng.random() for _ in range(4)],
                escalation_fractions=[rng.uniform(0.3, 0.6) for _ in range(4)],
            )
        )
    return out


def _complexity_level(x: float) -> str:
    return "low" if x < 0.8 else ("high" if x > 1.25 else "medium")


def _add_realism(t: Ticket, cfg: SimConfig, rng: random.Random) -> None:
    """v3 extras: customer tier, multi-issue tickets, upset customers, a noisy complexity hint."""
    t.customer_tier = _weighted_choice(rng, cfg.tier_mix)
    multi = rng.random() < cfg.multi_issue_rate
    second = rng.choice([c for c in CATEGORY_CODES if c != t.true_category])
    if multi:
        t.true_secondary = second
        t.secondary_category = second  # assume the understanding step spots the second issue
    t.escalation_risk = rng.random() < cfg.escalation_risk_rate
    level = _complexity_level(t.complexity)
    noisy = rng.random() < 0.2
    flip = rng.choice(["low", "medium", "high"])
    if cfg.observe_complexity:
        t.complexity_level = flip if noisy else level


def generate_oof(team: list[Engineer], days: int, probability: float, seed: int) -> dict[str, set[int]]:
    """Randomly mark engineer-days as out of office."""
    rng = random.Random(seed * 7919 + 17)
    return {e.id: {d for d in range(days + 30) if rng.random() < probability} for e in team}


def generate_training_set(n: int, seed: int = 123) -> list[dict]:
    """Template-generated, labelled tickets for training the v2 ML baseline."""
    rng = random.Random(seed)
    rows = []
    for _ in range(n):
        cat = rng.choice(CATEGORY_CODES)
        lang = rng.choice(["zh", "en"])
        title, body = generate_text(cat, lang, rng)
        rows.append({"title": title, "body": body, "language": lang, "category": cat})
    return rows
