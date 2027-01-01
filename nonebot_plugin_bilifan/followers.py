"""Read-only public follower counts. No login cookies are sent."""

import asyncio
import json
import time
from dataclasses import dataclass
from datetime import date

import aiohttp
from nonebot import get_bots, on_command
from nonebot.adapters import Bot, Message
from nonebot.adapters.onebot.v11 import MessageEvent
from nonebot.log import logger
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot_plugin_alconna import UniMessage

from .settings import ROOT, save_text

path = ROOT / "followers.json"
_lock = asyncio.Lock()


def read():
    return (
        json.loads(path.read_text("utf8"))
        if path.exists()
        else {"counts": {}, "alerts": {}}
    )


def save(data):
    save_text(path, json.dumps(data, ensure_ascii=False))


async def fetch(uid):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as client:
        for attempt in range(2):
            try:
                async with client.get(
                    "https://api.bilibili.com/x/relation/stat",
                    params={"vmid": uid},
                    headers={"Referer": "https://space.bilibili.com/"},
                ) as resp:
                    if resp.status >= 500 and not attempt:
                        continue
                    if resp.status != 200:
                        return None
                    body = await resp.json()
                    count = (body.get("data") or {}).get("follower")
                    return (
                        count
                        if body.get("code") == 0 and type(count) is int and count >= 0
                        else None
                    )
            except (
                aiohttp.ClientError,
                asyncio.TimeoutError,
                ValueError,
                AttributeError,
            ):
                if not attempt:
                    await asyncio.sleep(0.5)
    return None


async def get(uid):
    async with _lock:
        old = read()["counts"].get(uid)
        if (
            old
            and old["day"] == date.today().isoformat()
            and 0 <= time.time() - old["time"] < 300
        ):
            return old
        current = await fetch(uid)
        if current is None:
            return None
        today = date.today().isoformat()
        base = old["base"] if old and old["day"] == today else current
        row = dict(time=time.time(), day=today, base=base, count=current)
        data = read()
        data["counts"][uid] = row
        save(data)
        return row


@dataclass
class Panel:
    records: list
    mode = "UP 主粉丝"
    name = "公开数据 · 与今日首次记录比较"
    page = pages = 1

    @property
    def rows(self):
        return [
            (
                f"UID {uid}",
                "",
                [
                    f"粉丝 {r['count']:,}     今日变化 {r['count'] - r['base']:+,}"
                    if r
                    else "暂未取得数据"
                ],
            )
            for uid, r in self.records
        ]

    def metrics(self):
        valid = [r for _, r in self.records if r]
        return [
            (str(len(self.records)), "查询人数"),
            (str(len(valid)), "有效结果"),
            (str(sum(r["count"] > r["base"] for r in valid)), "涨粉人数"),
            (f"{sum(r['count'] - r['base'] for r in valid):+,}", "合计变化"),
        ]

    def footer(self):
        return "公开粉丝数缓存 5 分钟　/　B粉丝 提醒 UID 目标数"

    def text(self):
        return "\n".join(name + " · " + lines[0] for name, _, lines in self.rows)


async def notify():
    for key, sub in list(read()["alerts"].items()):
        bot = get_bots().get(sub["bot"])
        if not bot:
            continue
        row = await get(sub["uid"])
        if not row or row["count"] < sub["goal"] or read()["alerts"].get(key) != sub:
            continue
        try:
            target = (
                {"group_id": sub["group"]} if sub["group"] else {"user_id": sub["user"]}
            )
            await bot.call_api(
                "send_msg",
                message=f"UID {sub['uid']} 粉丝已达 {row['count']:,}，目标 {sub['goal']:,}",
                **target,
            )
        except Exception as exc:
            logger.warning(f"粉丝提醒发送失败 {type(exc).__name__}")
            continue
        data = read()
        if data["alerts"].get(key) == sub:
            del data["alerts"][key]
            save(data)


command = on_command("B粉丝", aliases={"b粉丝"}, block=True)


@command.handle()
async def handle(
    bot: Bot, event: MessageEvent, matcher: Matcher, args: Message = CommandArg()
):
    parts = args.extract_plain_text().split()
    action = parts.pop(0) if parts and parts[0] in {"提醒", "取消"} else ""
    if (
        not parts
        or len(parts) > 5
        or any(not s.isdecimal() or len(s) > 18 or int(s) < 1 for s in parts)
        or (action and len(parts) != (2 if action == "提醒" else 1))
    ):
        await matcher.finish(
            "用法：B粉丝 UID [UID…]，最多5个；B粉丝 提醒 UID 目标数；B粉丝 取消 UID"
        )
    ids = [str(int(s)) for s in parts]
    if action:
        from . import scheduler

        group = getattr(event, "group_id", 0)
        key = f"{bot.self_id}/{group}/{event.user_id}/{ids[0]}"
        data = read()
        alerts = data["alerts"]
        if action == "取消":
            alerts.pop(key, None)
            save(data)
            await matcher.finish("已取消提醒")
        if scheduler is None or not scheduler.get_job("bilifan_milestones"):
            await matcher.finish("定时任务未启动")
        if len(alerts) >= 100 and key not in alerts:
            await matcher.finish("提醒已达上限")
        alerts[key] = dict(
            bot=bot.self_id,
            group=group,
            user=event.user_id,
            uid=ids[0],
            goal=int(ids[1]),
        )
        save(data)
        await matcher.finish("已登记，每10分钟检查一次，达到目标后在本会话提醒一次")
    from .report import render

    panel = Panel([(uid, await get(uid)) for uid in dict.fromkeys(ids)])
    try:
        (image,) = await asyncio.to_thread(render, panel)
        await UniMessage.image(raw=image).send()
    except Exception:
        await matcher.send(panel.text())
