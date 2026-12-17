"""Writes data/eval/labeled_tickets.jsonl: the hand-written v2 evaluation set.

96 tickets = 8 categories x 12 (6 English + 6 Chinese), written by hand in
everyday language, NOT generated from the simulator templates.

difficulty:
  easy - the ticket says what it is about in normal words
  hard - one of these traps:
         no_keywords         - describes the problem without the usual terms
         misleading_keywords - mentions another category's words; root cause is different

Keep this file as the single place where the evaluation set is edited, so the
labels and the reasoning behind hard cases stay reviewable.
"""

import json
from pathlib import Path

E, H = "easy", "hard"
NK, MK = "no_keywords", "misleading_keywords"

ROWS = [
    # ------------------------------------------------------------ identity_access
    ("identity_access", "en", E, None, "Locked out of my account",
     "After entering the wrong password a few times my account is locked. I need it unlocked to work today."),
    ("identity_access", "en", E, None, "MFA code not accepted",
     "The authenticator app gives me a 6-digit code but the sign-in page says it's invalid every time."),
    ("identity_access", "en", E, None, "New employee can't access the dashboard",
     "Our new analyst signs in fine but gets 'insufficient permissions' on the reporting dashboard. Please grant her the viewer role."),
    ("identity_access", "en", E, None, "SSO redirect loop",
     "When I click 'Sign in with company account' the page keeps redirecting back to the login screen."),
    ("identity_access", "en", H, NK, "Phone replaced, now stuck",
     "I got a new phone over the weekend and the app that gives me the 6 digit numbers is gone. How do I get back in?"),
    ("identity_access", "en", H, MK, "Got an email saying I'm disabled",
     "I received an email saying my account was disabled for inactivity. I'm still employed here - please re-enable it so I can log in."),
    ("identity_access", "zh", E, None, "账号被锁了", "密码输错几次后账号被锁定，麻烦帮忙解锁。"),
    ("identity_access", "zh", E, None, "收不到登录短信验证码", "登录时手机一直收不到短信验证码，卡在验证这一步。"),
    ("identity_access", "zh", E, None, "没有权限访问后台", "新同事登录管理后台提示权限不足，需要给他开通管理员角色。"),
    ("identity_access", "zh", E, None, "单点登录失败", "用公司账号单点登录的时候报错，说身份提供方返回了无效响应。"),
    ("identity_access", "zh", H, NK, "进不去了", "早上换了新手机，以前那个生成六位数字的软件没了，现在怎么都进不去系统。"),
    ("identity_access", "zh", H, MK, "邮件说我的账户被停用", "今天收到一封邮件说我的账户因为长期未使用被停用了，可我一直在用，麻烦恢复一下，不然登录不了。"),
    # ------------------------------------------------------------ email_delivery
    ("email_delivery", "en", E, None, "Not receiving emails from outside",
     "Since this morning our sales mailbox gets internal mail but nothing from external senders."),
    ("email_delivery", "en", E, None, "Messages bounce with 550 error",
     "Every email I send to our supplier bounces back with '550 recipient address rejected'."),
    ("email_delivery", "en", E, None, "Our newsletters land in junk",
     "Customers tell us our emails go straight to their spam folder."),
    ("email_delivery", "en", E, None, "Meeting invites not showing up",
     "I send meeting invitations but attendees say they never get them in their calendar."),
    ("email_delivery", "en", H, NK, "Customer says we never replied",
     "A client claims they never got our replies over the last week, but I can see them in my Sent folder."),
    ("email_delivery", "en", H, MK, "New-device sign-in alerts stopped",
     "Users used to get a notification message whenever someone signed in from a new device. Since Monday nobody receives those messages in their inbox."),
    ("email_delivery", "zh", E, None, "收不到外部邮件", "我们部门邮箱从昨天开始收不到公司外部发来的邮件。"),
    ("email_delivery", "zh", E, None, "发邮件被退回", "给客户发的邮件都被退信，提示收件人地址被拒绝。"),
    ("email_delivery", "zh", E, None, "邮件进了垃圾箱", "客户反馈我们发的通知邮件全进了垃圾邮件文件夹。"),
    ("email_delivery", "zh", E, None, "共享邮箱没有新邮件", "客服共享邮箱这两天一封新邮件都没有，但客户说已经发了。"),
    ("email_delivery", "zh", H, NK, "客户说没收到我们的回复", "客户说过去一周都没收到我们的回复，可是在我的已发送里都能看到。"),
    ("email_delivery", "zh", H, MK, "压缩包发不出去", "我给合作方发一个 30MB 的压缩包，一直提示发送失败，小一点的文件就能发出去。"),
    # ------------------------------------------------------------ network_connectivity
    ("network_connectivity", "en", E, None, "VPN drops every 10 minutes",
     "My VPN connection keeps disconnecting every ten minutes while working from home."),
    ("network_connectivity", "en", E, None, "DNS not resolving our portal",
     "From the branch office, the portal hostname does not resolve. nslookup returns NXDOMAIN."),
    ("network_connectivity", "en", E, None, "Proxy blocks the service",
     "Behind the corporate proxy, requests to the service time out; on a mobile hotspot they work."),
    ("network_connectivity", "en", E, None, "Certificate error on connect",
     "The client shows 'certificate not trusted' when connecting to the server."),
    ("network_connectivity", "en", H, MK, "Everything is slow only in the Shanghai office",
     "Pages take 30 seconds to load in our Shanghai office, but colleagues in Singapore using the same laptops have no problem."),
    ("network_connectivity", "en", H, MK, "Can't log in from the office Wi-Fi",
     "On the office Wi-Fi the login page never finishes loading. On my phone's 4G I can sign in immediately."),
    ("network_connectivity", "zh", E, None, "VPN 连不上", "在家用 VPN 一直连不上，提示连接超时。"),
    ("network_connectivity", "zh", E, None, "域名解析不了", "分公司这边访问门户网站提示域名无法解析。"),
    ("network_connectivity", "zh", E, None, "走代理访问超时", "公司网络通过代理访问服务一直超时，用手机热点就正常。"),
    ("network_connectivity", "zh", E, None, "证书错误", "客户端连接服务器时报证书不受信任。"),
    ("network_connectivity", "zh", H, MK, "上海办公室打开特别慢", "只有上海办公室打开页面要半分钟，新加坡同事用同样的电脑就很快。"),
    ("network_connectivity", "zh", H, MK, "公司 Wi-Fi 下登录页面打不开", "连公司 Wi-Fi 的时候登录页面一直转圈加载不出来，切到手机流量马上就能登录。"),
    # ------------------------------------------------------------ file_sync_storage
    ("file_sync_storage", "en", E, None, "Files not syncing to my laptop",
     "Documents I save on my desktop PC don't appear on my laptop anymore."),
    ("file_sync_storage", "en", E, None, "Lots of 'conflicted copy' files",
     "My folder is full of duplicates named 'conflicted copy'. Which one is the latest?"),
    ("file_sync_storage", "en", E, None, "Need to recover a deleted folder",
     "I deleted the Q3 project folder last Tuesday by mistake. Can it be restored?"),
    ("file_sync_storage", "en", E, None, "Storage full warning",
     "It says our storage quota is used up and I can't upload new files."),
    ("file_sync_storage", "en", H, NK, "My changes disappeared",
     "I edited the proposal on the train while offline, and when I got back online the version on my other computer still has the old text."),
    ("file_sync_storage", "en", H, MK, "Partner can't open the link I emailed",
     "I emailed a partner a link to our design specs and they get 'item not found'. The document is definitely still there."),
    ("file_sync_storage", "zh", E, None, "文件不同步了", "台式机上保存的文件在笔记本上看不到了。"),
    ("file_sync_storage", "zh", E, None, "好多冲突副本", "文件夹里出现很多带“冲突副本”字样的文件，不知道哪个是最新的。"),
    ("file_sync_storage", "zh", E, None, "误删文件夹想恢复", "上周二不小心删了项目文件夹，能恢复吗？"),
    ("file_sync_storage", "zh", E, None, "存储空间满了", "提示存储配额已用完，新文件传不上去。"),
    ("file_sync_storage", "zh", H, NK, "改的内容不见了", "我在高铁上离线改了方案，回到有网的地方以后，另一台电脑上还是旧的内容。"),
    ("file_sync_storage", "zh", H, MK, "发给客户的链接打不开", "我把设计文档的链接用邮件发给客户，对方打开提示找不到项目，文档明明还在。"),
    # ------------------------------------------------------------ billing_license
    ("billing_license", "en", E, None, "Double charge on my card",
     "We were charged twice for the annual subscription this month."),
    ("billing_license", "en", E, None, "Refund request",
     "We cancelled within the trial period and would like a refund."),
    ("billing_license", "en", E, None, "Wrong company name on invoice",
     "Please correct the company name on invoice INV-4471."),
    ("billing_license", "en", E, None, "Need 10 more licenses",
     "We onboarded ten new staff and have no free license seats left."),
    ("billing_license", "en", H, MK, "New hires can't sign in",
     "Five new hires get 'no license assigned' when they try to sign in. We think we ran out."),
    ("billing_license", "en", H, NK, "Why is this month higher?",
     "We paid noticeably more this month than last month and nobody on our side changed anything."),
    ("billing_license", "zh", E, None, "重复扣费", "这个月同一个订阅扣了两次款。"),
    ("billing_license", "zh", E, None, "申请退款", "试用期内已经取消，想申请退款。"),
    ("billing_license", "zh", E, None, "发票抬头错误", "发票上的公司抬头写错了，请帮忙重开。"),
    ("billing_license", "zh", E, None, "许可证不够", "新入职十个人，没有空余的许可证可以分配了。"),
    ("billing_license", "zh", H, MK, "新同事登录提示未分配许可证", "五个新同事登录时提示“未分配许可证”，应该是买的不够了。"),
    ("billing_license", "zh", H, NK, "这个月怎么多了这么多钱", "这个月比上个月多付了不少，我们这边什么都没改过。"),
    # ------------------------------------------------------------ performance_crash
    ("performance_crash", "en", E, None, "App crashes on launch",
     "The desktop app crashes immediately after the splash screen."),
    ("performance_crash", "en", E, None, "Client freezes with big documents",
     "Opening a 200-page document freezes the app for several minutes."),
    ("performance_crash", "en", E, None, "High CPU when idle",
     "The client uses 80% CPU even when I'm not doing anything."),
    ("performance_crash", "en", E, None, "App not responding after update",
     "Since the last update, the window often shows 'not responding'."),
    ("performance_crash", "en", H, NK, "Laptop fan goes crazy",
     "Whenever the app is open my laptop gets hot, the fan is loud, and typing has a delay."),
    ("performance_crash", "en", H, MK, "Exporting a report kills the app",
     "When I click export on the monthly report, the app just disappears without any error."),
    ("performance_crash", "zh", E, None, "一打开就闪退", "桌面客户端启动画面一过就闪退。"),
    ("performance_crash", "zh", E, None, "打开大文档卡死", "打开两百页的文档时软件会卡住好几分钟。"),
    ("performance_crash", "zh", E, None, "CPU 占用很高", "什么都不做客户端也占用 80% 的 CPU。"),
    ("performance_crash", "zh", E, None, "更新后经常无响应", "上次更新以后窗口经常显示“未响应”。"),
    ("performance_crash", "zh", H, NK, "电脑发烫风扇狂转", "只要开着这个软件电脑就发烫，风扇很响，打字还有延迟。"),
    ("performance_crash", "zh", H, MK, "导出报表时软件直接消失", "点导出月度报表，软件直接消失了，也没有任何报错。"),
    # ------------------------------------------------------------ data_database
    ("data_database", "en", E, None, "Query timing out",
     "A SQL query on the orders table that used to take 2 seconds now times out."),
    ("data_database", "en", E, None, "CSV import fails",
     "Importing our customer CSV stops at row 5,000 with a format error."),
    ("data_database", "en", E, None, "Restore yesterday's backup",
     "We need the database restored from last night's backup."),
    ("data_database", "en", E, None, "Migration error",
     "Running the schema migration fails with 'column already exists'."),
    ("data_database", "en", H, NK, "Dashboard totals don't match",
     "The revenue total on our dashboard is lower than what finance calculated from the raw records."),
    ("data_database", "en", H, MK, "Monthly report page is very slow",
     "Generating the monthly report takes 15 minutes now. The app itself is fine; it is the step that pulls the numbers that is slow."),
    ("data_database", "zh", E, None, "查询超时", "订单表上一个原来两秒的 SQL 查询现在会超时。"),
    ("data_database", "zh", E, None, "CSV 导入失败", "导入客户 CSV 到第五千行报格式错误。"),
    ("data_database", "zh", E, None, "恢复昨晚的备份", "需要把数据库恢复到昨晚的备份。"),
    ("data_database", "zh", E, None, "迁移报错", "执行表结构迁移时报“列已存在”。"),
    ("data_database", "zh", H, NK, "看板上的金额对不上", "看板上的收入合计比财务用原始记录算出来的少。"),
    ("data_database", "zh", H, MK, "月报生成特别慢", "现在生成一次月报要十五分钟，软件本身不卡，是取数那一步慢。"),
    # ------------------------------------------------------------ api_integration
    ("api_integration", "en", E, None, "API returns 401",
     "Our integration gets 401 Unauthorized on every call since we rotated the client secret."),
    ("api_integration", "en", E, None, "Webhooks stopped",
     "Our webhook endpoint hasn't received any events since yesterday."),
    ("api_integration", "en", E, None, "429 rate limit during sync",
     "Our nightly sync hits 429 Too Many Requests after about 1,000 calls."),
    ("api_integration", "en", E, None, "SDK returns 500",
     "Calling the SDK's create_order method returns HTTP 500 for valid payloads."),
    ("api_integration", "en", H, MK, "Service account can't authenticate anymore",
     "Our backend job authenticates with a client ID and secret. Since this morning it's rejected, but people can log in to the website normally."),
    ("api_integration", "en", H, NK, "Orders stopped flowing into our ERP",
     "New orders used to show up automatically in our ERP every few minutes. Since Friday nothing comes through."),
    ("api_integration", "zh", E, None, "接口返回 401", "更换密钥后，我们的集成调用接口都返回 401。"),
    ("api_integration", "zh", E, None, "Webhook 收不到事件", "我们的 Webhook 接收地址从昨天开始收不到任何事件。"),
    ("api_integration", "zh", E, None, "同步时触发 429 限流", "夜间同步调用一千次左右就返回 429。"),
    ("api_integration", "zh", E, None, "SDK 调用返回 500", "调用 SDK 的创建订单方法，正常参数也返回 500。"),
    ("api_integration", "zh", H, MK, "后台程序认证不通过", "我们的后台程序用客户端 ID 和密钥做认证，今天早上开始被拒绝，但员工登录网站都正常。"),
    ("api_integration", "zh", H, NK, "订单不再自动进 ERP 了", "以前新订单每隔几分钟会自动进到我们的 ERP，从周五开始一条都没有。"),
]


def main() -> None:
    out = Path(__file__).resolve().parents[1] / "data" / "eval" / "labeled_tickets.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        for i, (cat, lang, diff, trap, title, body) in enumerate(ROWS, 1):
            row = {"id": f"EV{i:03d}", "title": title, "body": body, "language": lang,
                   "category": cat, "difficulty": diff, "trap": trap}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"wrote {len(ROWS)} tickets to {out}")


if __name__ == "__main__":
    main()
