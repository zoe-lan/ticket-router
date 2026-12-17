"""Writes data/eval/holdout_tickets.jsonl: a HARDER, held-out evaluation set.

Why a second set? The first set (build_eval_set.py) was written by the same person
who wrote the prompt and the keyword rules, and two of the prompt's examples turned
out to describe the same situations as some test tickets ("leakage"). This set was
written afterwards, is never looked at when editing prompts or rules, and is more
like real mail: forwarded threads, signatures, typos, mixed Chinese/English, two
problems in one ticket, and descriptions that never name the technical area.

48 tickets = 8 categories x 6 (3 English + 3 Chinese). All are "hard".
`secondary` is set when a ticket clearly has a second, less important issue.

trap:
  realistic_noise     - signatures, forwards, typos, vague wording
  multi_issue         - two problems; `category` is the one blocking the customer
  misleading_keywords - mentions another category's words
  no_keywords         - never names the technical area
"""

import json
from pathlib import Path

RN, MI, MK, NK = "realistic_noise", "multi_issue", "misleading_keywords", "no_keywords"

ROWS = [
    # ------------------------------------------------------------ identity_access
    ("identity_access", None, "en", RN, "Fw: urgent - can't get into anything",
     "Hi, see below from our CFO. ---- Forwarded message ---- I'm travelling and every time I try to open my mail on the "
     "hotel laptop it asks me to approve on my phone, but my phone was stolen yesterday. Please sort this out ASAP. "
     "Regards, Amanda | Executive Assistant"),
    ("identity_access", None, "en", NK, "Contractor extended but locked out",
     "We extended a contractor's contract until March but on the 1st he started getting 'your account has been disabled'. "
     "Can you turn him back on and make it end on 31 March instead?"),
    ("identity_access", None, "en", RN, "cant acess portal after name change",
     "i got married and HR changed my surname. since then the portal says user not found when i use my new email. "
     "old email dont work either"),
    ("identity_access", None, "zh", NK, "外包同事合同续了但进不去", "外包同事合同续到三月，但月初开始就提示“您的帐户已被禁用”，麻烦恢复，并把截止日期改成 3 月 31 日。"),
    ("identity_access", None, "zh", RN, "改名后登不上 portal", "我结婚后 HR 改了姓，用新邮箱进 portal 显示 user not found，旧邮箱也不行，急。"),
    ("identity_access", "email_delivery", "zh", MI, "手机丢了，还有邮件发不出去",
     "手机被偷了，现在每次登录都要在手机上批准，根本进不去。另外 Outlook 里有几封邮件一直显示发送中。主要是先让我能进去。"),
    # ------------------------------------------------------------ email_delivery
    ("email_delivery", None, "en", RN, "Gmail users rejecting us",
     "Since we moved our website to a new host last week, anything we send to gmail addresses comes back with "
     "'unauthenticated sender'. Internal mail is fine. -- Tom, IT (sent from my iPhone)"),
    ("email_delivery", None, "en", NK, "Two shared inboxes talking to each other",
     "Two of our shared inboxes keep auto-replying to each other and there are now 4,000 messages. How do we stop it?"),
    ("email_delivery", None, "en", NK, "Customers say our replies look blank",
     "Several customers say what they get from our support address is empty, just a grey box. In my Sent items everything looks normal."),
    ("email_delivery", None, "zh", RN, "发给 Gmail 的都被拒", "上周把官网迁到新服务器后，发给 Gmail 的邮件都被退回，提示 unauthenticated sender，内部的正常。"),
    ("email_delivery", None, "zh", NK, "两个共享收件箱互相回复", "两个共享收件箱一直互相自动回复，已经堆了四千多封，怎么停下来？"),
    ("email_delivery", "billing_license", "zh", MI, "账单提醒进了垃圾箱，顺便问下发票",
     "我们每月给客户的账单提醒全进了对方的垃圾箱，客户说没收到。顺便问一下上个月发票能不能改抬头。"),
    # ------------------------------------------------------------ network_connectivity
    ("network_connectivity", None, "en", NK, "Video calls fine, our app never loads at the new branch",
     "At our new branch the app shows a spinner forever. Video calls and websites work. Our IT thinks port 8443 might be blocked."),
    ("network_connectivity", None, "en", RN, "Intermittent handshake failed since Saturday",
     "Since IT replaced the office router on Saturday, about one in five requests fails with 'handshake failed'. "
     "Restarting the laptop sometimes helps. Thx, Raj"),
    ("network_connectivity", None, "en", MK, "Reports time out only for people at home",
     "Everyone in the office can open the monthly reports. People working from home get 'gateway timeout' on the same reports. "
     "Same accounts, same browser."),
    ("network_connectivity", None, "zh", NK, "新分公司系统一直转圈", "新分公司那边系统一直转圈，视频会议和网页都正常。IT 说可能是 8443 端口被封了。"),
    ("network_connectivity", None, "zh", MK, "在家的同事打不开报表", "办公室里都能打开月度报表，在家办公的同事打开同样的报表提示 gateway timeout，账号和浏览器都一样。"),
    ("network_connectivity", None, "zh", RN, "换了路由器后时好时坏", "周六 IT 换了路由器，之后大概五次请求有一次报 handshake failed，重启电脑有时候能好。"),
    # ------------------------------------------------------------ file_sync_storage
    ("file_sync_storage", None, "en", NK, "My manager sees newer versions than I do",
     "My manager and I open the same team folder. She sees what she saved this morning; on my laptop it's still last week's, "
     "and the status icon says 'up to date'."),
    ("file_sync_storage", None, "en", RN, "New laptop, half my stuff missing",
     "IT gave me a new laptop yesterday. Desktop and Documents came back but everything in 'Projects' is missing and those "
     "folders show a red cross. Also my second monitor doesn't work but that's less important. Best, Priya"),
    ("file_sync_storage", None, "en", NK, "Budget sheet overwritten",
     "Someone overwrote our budget spreadsheet with an old copy on Tuesday. Can we get back what it looked like on Monday evening?"),
    ("file_sync_storage", None, "zh", NK, "我和经理看到的不一样", "我和经理打开同一个团队文件夹，她看到的是今天早上改过的，我电脑上还是上周的，状态图标却显示已是最新。"),
    ("file_sync_storage", None, "zh", RN, "换了新电脑，一半东西没了", "IT 昨天给我换了新电脑，桌面和文档都回来了，但“项目”文件夹里的都不见了，图标上有个红叉。"),
    ("file_sync_storage", None, "zh", NK, "预算表被旧的覆盖了", "周二有人用旧的把预算表覆盖了，能找回周一晚上的样子吗？"),
    # ------------------------------------------------------------ billing_license
    ("billing_license", None, "en", RN, "Renewal quote doesn't match headcount",
     "Our renewal quote shows 120 seats but we only have 95 people. Before we sign, can someone explain where 120 comes from? "
     "Thanks, Procurement team"),
    ("billing_license", None, "en", MK, "Menus greyed out after the trial",
     "Our trial ended on Friday and now the reporting and API menus are greyed out. Nothing is broken, we just need to know "
     "which plan includes them and what it costs."),
    ("billing_license", None, "en", MI, "Wrong currency on our bill + download error",
     "Our bill is in USD but our contract is in SGD. Also the download button on that page gives an error, but mainly we need "
     "the currency fixed."),
    ("billing_license", None, "zh", RN, "续费报价人数不对", "续费报价写的是 120 个座位，可我们只有 95 个人。签之前想弄清楚 120 是怎么来的。——采购部"),
    ("billing_license", None, "zh", MK, "试用结束后菜单都灰了", "上周五试用到期，现在报表和 API 菜单都变灰了。不是坏了，只是想知道哪个方案包含这些功能、多少钱。"),
    ("billing_license", None, "zh", MI, "invoice 币种错了", "我们的 invoice 是美元，但合同是新币，请改一下。另外那个页面的下载按钮报错，不过主要是先改币种。"),
    # ------------------------------------------------------------ performance_crash
    ("performance_crash", None, "en", MK, "Everything freezes when I paste from a spreadsheet",
     "If I paste more than about 50 rows from a spreadsheet into the editor, the whole window freezes and I have to force quit. "
     "Small pastes are fine."),
    ("performance_crash", None, "en", MK, "Gets slower every hour until restart",
     "Fresh start: fast. After two or three hours everything lags, typing too. Restart fixes it. The network speed test is fine. "
     "Task Manager shows memory going up all day."),
    ("performance_crash", None, "en", RN, "keeps closing on its own",
     "Hi, since Tuesday's update the program just closes randomly, maybe 3-4 times a day, no message. Lost unsaved work twice. "
     "Kind regards, Ming Wei Tan, Finance Dept, ext. 4021"),
    ("performance_crash", None, "zh", MK, "从表格粘贴就卡住", "从表格里粘贴五十行以上到编辑器，整个窗口就卡住，只能强制退出，少量粘贴没问题。"),
    ("performance_crash", None, "zh", MK, "越用越卡，重启就好", "刚打开很快，用两三个小时以后什么都卡，打字都慢，重启就好。网速测过没问题，任务管理器里内存一整天都在涨。"),
    ("performance_crash", None, "zh", RN, "程序老是自己关掉", "周二更新以后，程序一天会莫名其妙关掉三四次，没有任何提示，已经丢了两次没保存的内容。——财务部 陈明伟 分机 4021"),
    # ------------------------------------------------------------ data_database
    ("data_database", None, "en", NK, "Same customer twice after the overnight job",
     "Since Monday our customer list has duplicates: same email, two IDs. It seems to happen after the overnight job. About 300 affected."),
    ("data_database", None, "en", MK, "New records don't show up in search",
     "Records created today don't show up in search, older ones do. The app is fast, no errors; new entries just aren't "
     "searchable until the next day."),
    ("data_database", "billing_license", "en", MI, "Undo last night's bulk change + quick seats question",
     "A bulk update last night set every order's status to 'cancelled'. We need everything put back as it was at 6pm yesterday. "
     "Unrelated: how many seats do we have left?"),
    ("data_database", None, "zh", NK, "夜间任务后客户重复了", "从周一开始客户列表出现重复，同一个邮箱两个 ID，好像是夜里那个任务跑完之后出现的，大约三百个。"),
    ("data_database", None, "zh", MK, "新建的记录搜不到", "今天新建的记录搜不到，旧的可以。软件很快也没报错，就是新的要到第二天才能搜到。"),
    ("data_database", "billing_license", "zh", MI, "昨晚批量修改把订单全改成取消了",
     "昨晚一次批量修改把所有订单状态都改成了“已取消”，需要恢复到昨天下午六点的样子。另外想问一下我们还剩几个座位。"),
    # ------------------------------------------------------------ api_integration
    ("api_integration", None, "en", NK, "Our shop stopped getting stock levels",
     "Our online shop pulls stock levels from your system every 15 minutes. Since this morning the numbers haven't changed "
     "and our logs say 'invalid_client'."),
    ("api_integration", None, "en", MK, "Integration user locked?",
     "The account our middleware uses to call you keeps getting 'token expired' even right after we request a new one. "
     "Human users log in fine."),
    ("api_integration", "billing_license", "en", MI, "FW: double bookings from payment callback",
     "Forwarding from our dev team: when your payment callback retries, our system books the order twice. Do retries send "
     "the same event ID? (Finance also wants to know if they'll be refunded, but dev question first.)"),
    ("api_integration", None, "zh", NK, "网店不更新库存了", "我们网店每 15 分钟从你们系统拉一次库存，从今天早上开始数字不动了，日志里是 invalid_client。"),
    ("api_integration", None, "zh", MK, "中间件的账号一直 token 过期", "我们中间件调用你们用的那个账号，刚拿到新的 token 也提示 token expired，员工登录都正常。"),
    ("api_integration", "billing_license", "zh", MI, "支付回调重试导致重复下单",
     "开发同事反馈：你们的支付回调重试时，我们系统会重复下单。想确认重试时事件 ID 是否相同？财务也想问能不能退款，但先解决开发的问题。"),
]


def main() -> None:
    out = Path(__file__).resolve().parents[1] / "data" / "eval" / "holdout_tickets.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for i, (cat, sec, lang, trap, title, body) in enumerate(ROWS, 1):
            row = {"id": f"HO{i:03d}", "title": title, "body": body, "language": lang, "category": cat,
                   "secondary": sec, "difficulty": "hard", "trap": trap}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"wrote {len(ROWS)} tickets to {out}")


if __name__ == "__main__":
    main()
