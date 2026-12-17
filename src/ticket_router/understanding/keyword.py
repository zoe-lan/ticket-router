"""Baseline 1: hand-written keyword rules (bilingual).

This is what most teams build first. It is fast, free and explainable, and it
breaks on tickets that describe a problem without the expected words, or that
mention another category's words ("I can't log in because the VPN is down").

The keyword lists come from domain knowledge, NOT from looking at the evaluation
set. Tuning rules on the test set would make the evaluation meaningless.
"""

from __future__ import annotations

import re
import time

from .base import Prediction

KEYWORDS: dict[str, dict[str, list[str]]] = {
    "identity_access": {
        "en": ["login", "log in", "sign in", "sign-in", "signin", "password", "mfa", "2fa", "two-factor",
               "verification code", "sso", "single sign-on", "locked", "lockout", "permission", "access denied", "role", "account"],
        "zh": ["登录", "登陆", "密码", "验证码", "多重验证", "双重验证", "单点登录", "锁定", "权限", "账号", "账户"],
    },
    "email_delivery": {
        "en": ["email", "e-mail", "mail", "mailbox", "inbox", "bounce", "bounced", "ndr", "spam", "junk",
               "invitation", "meeting invite", "calendar", "smtp"],
        "zh": ["邮件", "邮箱", "退信", "垃圾邮件", "收件", "发件", "会议邀请", "日历"],
    },
    "network_connectivity": {
        "en": ["vpn", "dns", "proxy", "firewall", "timeout", "timed out", "connection", "disconnect", "network",
               "ssl", "tls", "certificate", "latency", "nxdomain"],
        "zh": ["网络", "断开", "断线", "掉线", "代理", "防火墙", "超时", "连接", "证书", "域名", "解析"],
    },
    "file_sync_storage": {
        "en": ["sync", "syncing", "file", "files", "folder", "conflict", "storage", "quota", "deleted", "sharing link", "share link"],
        "zh": ["同步", "文件", "文件夹", "冲突", "存储", "空间", "配额", "共享链接", "误删"],
    },
    "billing_license": {
        "en": ["invoice", "billing", "bill", "charge", "charged", "refund", "payment", "subscription", "license",
               "licence", "seat", "seats", "plan", "renewal", "price", "credit card"],
        "zh": ["发票", "账单", "扣费", "扣款", "退款", "付款", "支付", "订阅", "许可证", "授权", "套餐", "续费", "价格"],
    },
    "performance_crash": {
        "en": ["crash", "crashes", "freeze", "freezes", "frozen", "hang", "hangs", "slow", "not responding", "cpu",
               "memory", "lag", "performance"],
        "zh": ["崩溃", "闪退", "卡死", "卡顿", "慢", "无响应", "未响应", "内存", "性能"],
    },
    "data_database": {
        "en": ["database", "db", "query", "sql", "import", "export", "csv", "backup", "report", "data", "migration",
               "schema", "deadlock"],
        "zh": ["数据库", "查询", "导入", "导出", "备份", "报表", "数据", "迁移", "死锁"],
    },
    "api_integration": {
        "en": ["api", "webhook", "sdk", "endpoint", "401", "403", "429", "500", "rate limit", "integration",
               "connector", "oauth", "token", "callback", "rest"],
        "zh": ["接口", "集成", "连接器", "限流", "回调", "令牌"],
    },
}


def _compile(word: str) -> re.Pattern:
    if re.search(r"[\u4e00-\u9fff]", word):  # Chinese: plain substring match
        return re.compile(re.escape(word))
    return re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])")  # English: whole word


_PATTERNS = {cat: [_compile(w) for lang in d.values() for w in lang] for cat, d in KEYWORDS.items()}


class KeywordClassifier:
    name = "keyword"
    TITLE_WEIGHT = 2.0  # a keyword in the title counts double

    def predict(self, title: str, body: str) -> Prediction:
        t0 = time.perf_counter()
        title_l, body_l = title.lower(), body.lower()
        scores: dict[str, float] = {}
        hits: dict[str, list[str]] = {}
        for cat, patterns in _PATTERNS.items():
            s = 0.0
            for p in patterns:
                in_title = bool(p.search(title_l))
                in_body = bool(p.search(body_l))
                if in_title or in_body:
                    s += self.TITLE_WEIGHT * in_title + in_body
                    hits.setdefault(cat, []).append(p.pattern.replace("(?<![a-z0-9])", "").replace("(?![a-z0-9])", ""))
            if s > 0:
                scores[cat] = s
        latency = (time.perf_counter() - t0) * 1000
        if not scores:
            return Prediction(None, 0.0, extra={"hits": {}}, latency_ms=latency)
        best = max(scores, key=scores.get)  # ties: first category in taxonomy order
        confidence = scores[best] / sum(scores.values())
        return Prediction(best, round(confidence, 3), extra={"scores": scores, "hits": hits}, latency_ms=latency)
