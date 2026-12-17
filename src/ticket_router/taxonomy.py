"""The shared vocabulary of the whole system.

Ticket categories and engineer skills MUST use the same set of codes. If the
ticket side says "login problem" and the skill matrix says "Azure AD", the
router cannot match them. This module is that single source of truth.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CategoryInfo:
    code: str
    name_zh: str
    name_en: str
    description: str  # used in the LLM prompt, so keep it precise
    base_minutes: float  # typical wall-clock handling time for a Sev B ticket


CATEGORIES: dict[str, CategoryInfo] = {
    c.code: c
    for c in [
        CategoryInfo(
            "identity_access", "身份与登录", "Identity & sign-in",
            "Users cannot sign in, password resets, MFA / two-factor prompts, SSO, "
            "account lockouts, permission or role assignment, access denied to an app.",
            90,
        ),
        CategoryInfo(
            "email_delivery", "邮件收发", "Email delivery",
            "Emails not sent or not received, bounces / NDRs, spam filtering, "
            "mail flow rules, shared mailboxes, calendar invites not arriving.",
            120,
        ),
        CategoryInfo(
            "network_connectivity", "网络与连接", "Network & connectivity",
            "VPN, DNS resolution, proxy, firewall, timeouts reaching the service, "
            "certificate / TLS handshake errors, intermittent disconnects.",
            150,
        ),
        CategoryInfo(
            "file_sync_storage", "文件同步与存储", "File sync & storage",
            "Files not syncing between devices, sync conflicts, deleted or missing files, "
            "storage quota full, sharing links, file version restore.",
            110,
        ),
        CategoryInfo(
            "billing_license", "账单与许可证", "Billing & licensing",
            "Invoices, charges, refunds, payment methods, subscription renewal, "
            "license assignment or seat count, plan upgrade / downgrade.",
            60,
        ),
        CategoryInfo(
            "performance_crash", "性能与崩溃", "Performance & crashes",
            "Client app is slow, freezes, hangs, crashes on start, high CPU or memory, "
            "UI not responding. The problem is the app itself, not the network.",
            180,
        ),
        CategoryInfo(
            "data_database", "数据与数据库", "Data & database",
            "Database query errors or slow queries, data import / export, backup and restore "
            "of data, reporting data that is wrong or missing, schema or migration issues.",
            200,
        ),
        CategoryInfo(
            "api_integration", "API 与集成", "API & integrations",
            "REST API errors (401/403/429/500), webhooks not firing, SDK usage, OAuth app "
            "registration for an integration, third-party connector failures, rate limits.",
            160,
        ),
    ]
}

CATEGORY_CODES: list[str] = list(CATEGORIES)

# Severity A = most urgent.
SEVERITIES = ("A", "B", "C")

# How much a ticket of each severity "weighs" on someone's workload.
SEVERITY_LOAD_WEIGHT = {"A": 2.0, "B": 1.5, "C": 1.0}

# Target: work must START within this many working minutes (first-response SLA).
SEVERITY_SLA_MINUTES = {"A": 60.0, "B": 240.0, "C": 480.0}

# Urgent tickets also take longer end-to-end (more coordination, more updates).
SEVERITY_DURATION_MULTIPLIER = {"A": 1.3, "B": 1.0, "C": 0.8}

# Lower number = served first in an engineer's personal queue.
SEVERITY_PRIORITY = {"A": 0, "B": 1, "C": 2}

LANGUAGES = ("zh", "en")

# One simulated working day = 8 working hours. Nights and weekends are skipped.
MINUTES_PER_DAY = 480.0


def day_of(t: float) -> int:
    """Which working day (0, 1, 2, ...) a working-minute timestamp falls on."""
    return int(t // MINUTES_PER_DAY)
