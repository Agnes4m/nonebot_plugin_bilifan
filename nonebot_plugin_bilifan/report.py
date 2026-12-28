"""只读勋章面板。日累计、储蓄与任务进度分别展示。"""
import io
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .src import BiliUser

class ReportError(ValueError):
    pass


PAGE = 6
LABELS = {"like": "点赞", "watchLive": "观看直播", "sendDanmu": "弹幕"}


def clean(value, fallback="未知"):
    return " ".join(str(value or "").split())[:160] or fallback


def amount(value):
    return value if type(value) is int and value >= 0 else None


def light(value):
    if value in (1, "1"):
        return "已点亮"
    if value in (0, "0"):
        return "未点亮"
    return "状态未知"


def task_lines(data, savings_only=False):
    tasks = data.get("task_info")
    lines = []
    saved = amount(data.get("free_intimacy"))
    if saved is not None or data.get("reach_free_intimacy_limit") is True:
        label = "已达储蓄上限" if data.get("reach_free_intimacy_limit") is True else "储蓄亲密度"
        lines.append(f"{label}  {saved if saved is not None else '未知'}")
    if savings_only:
        return lines or ['储蓄数据未确认']
    count = 0
    for task in tasks if isinstance(tasks, list) else ():
        if not isinstance(task, dict):
            continue
        title = clean(task.get("title"), LABELS.get(task.get("jump_type"), "其他任务"))
        desc = clean(task.get("sub_title"), "")
        progress = re.search(r"(\d+)\s*/\s*(\d+)", desc)
        if progress:
            desc = "/".join(progress.groups())
        done = task.get("is_done")
        state = "已完成" if done is True else "未完成" if done is False else "未确认"
        lines.append("   ".join(filter(None, (title, desc, state))))
        count += 1
    if not count:
        lines.append("任务未确认，请查看 B 站粉丝团面板")
    return lines


@dataclass
class Report:
    name: str
    mode: str
    page: int
    pages: int
    total: int
    lit: int
    unknown: int
    feeds: list
    rows: list

    def metrics(self):
        points = str(sum(self.feeds)) if self.feeds else "—"
        return [(str(self.total), "勋章总数"), (str(self.lit), "已点亮"),
                (str(self.total - self.lit - self.unknown), "未点亮"), (points, "今日亲密度")]

    def footer(self):
        return (f"点亮状态未知 {self.unknown} 枚  ·  亲密度覆盖 {len(self.feeds)}/{self.total} 枚，含其他来源"
                + (f"  ·  下一页：{self.mode} {self.page + 1}" if self.page < self.pages else ""))

    def text(self):
        header = f"{self.name} · {self.mode}  {self.page}/{self.pages}"
        stats = "  ".join(f"{k} {v}" for v, k in self.metrics())
        return "\n".join([header, stats, self.footer()] + [
            f"{name}  {state}\n" + "\n".join(lines) for name, state, lines in self.rows
        ])


async def snapshot(client, mode, page):
    medals = client.medals
    total = len(medals)
    pages = max(1, (total + PAGE - 1) // PAGE)
    if not 1 <= page <= pages:
        raise ReportError(f"共 {pages} 页，请输入有效页码")
    feeds = []
    lights = []
    for item in medals:
        info = item["medal"]
        lights.append(light(info.get("is_lighted")))
        feed = amount(info.get("today_feed"))
        if feed is not None:
            feeds.append(feed)
    rows = []
    for item in medals[(page - 1) * PAGE:page * PAGE]:
        info = item["medal"]
        title = clean((item.get("anchor_info") or {}).get("nick_name"), "主播")
        medal = clean(info.get("medal_name"), "粉丝牌")
        state = light(info.get("is_lighted"))
        feed = amount(info.get("today_feed"))
        level = amount(info.get("level"))
        lines = [f"{medal}   Lv.{level if level is not None else '—'}   ·   今日亲密度 {feed if feed is not None else '未知'}"]
        if mode in ("粉丝牌任务", "粉丝牌报告", "今日亲密度"):
            try:
                detail = await client.api.medal_tasks(info["target_id"])
                lines.extend(task_lines(detail, mode == "今日亲密度"))
            except Exception:
                lines.append("详情未确认，请稍后重试")
        rows.append((title, state, lines))
    return Report(clean(client.name), mode, page, pages, total, lights.count("已点亮"),
                  lights.count("状态未知"), feeds, rows)


async def query(user, mode, page):
    client = BiliUser(user["access_key"], user.get("white_uid", ""), user.get("banned_uid", ""))
    try:
        account = await client.api.loginVerift()
        if not account or not account.get("mid"):
            raise ReportError("登录已失效，请重新发送【b站登录】")
        client.name = account.get("name")
        client.config = {"LEVEN": 120}
        await client.getMedals()
        return await snapshot(client, mode, page)
    finally:
        await client.session.close()


def font_file():
    paths = [os.getenv("BILIFAN_FONT"), "C:/Windows/Fonts/msyh.ttc",
             "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
             "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
             "/System/Library/Fonts/PingFang.ttc"]
    for path in paths:
        if path and Path(path).is_file():
            return path
    raise OSError("请设置 BILIFAN_FONT 指向中文字体")


def wrap(value, font, width):
    line = ""
    for char in value:
        if line and font.getlength(line + char) > width:
            yield line
            line = ""
        line += char
    if line:
        yield line


def render(report):
    """按文字像素宽度折行、按卡片高度分页，返回 PNG 列表。"""
    path = font_file()
    small, body, title, number, hero = [ImageFont.truetype(path, n) for n in (21, 25, 29, 40, 46)]
    ink, muted, cyan, pink = "#192D49", "#51677E", "#007B85", "#C33866"
    sheets = [[]]
    height = 0
    for name, state, lines in report.rows or [("暂无符合条件的勋章", "", [])]:
        heading = list(wrap(name, title, 648))
        content = [part for line in lines for part in wrap(line, body, 812)]
        for i in range(0, max(1, len(content)), 38):
            block = content[i:i + 38]
            h = 54 + 43 * len(heading) + 39 * len(block)
            if height + h > 2100 and sheets[-1]:
                sheets.append([])
                height = 0
            sheets[-1].append((heading, state, block, h))
            height += h + 16
    images = []
    for index, sheet in enumerate(sheets, 1):
        foot = list(wrap(report.footer(), small, 870))
        size = 336 + sum(row[-1] + 16 for row in sheet) + 34 * len(foot) + 32
        image = Image.new("RGB", (960, size), "#EFF4FA")
        d = ImageDraw.Draw(image)
        d.rectangle((0, 0, 960, 223), fill=ink)
        d.ellipse((680, -246, 1100, 174), fill="#254565")
        d.ellipse((816, -120, 1050, 114), fill="#316182")
        d.rounded_rectangle((46, 41, 56, 98), 5, fill="#FF86AB")
        d.text((76, 35), report.mode, fill="white", font=hero)
        badge = f"BILIFAN    /    {report.page:02} — {report.pages:02}"
        if len(sheets) > 1:
            badge += f"   ·   {index}/{len(sheets)}"
        d.text((911, 68), badge, font=small, fill="#CCF5FF", anchor="rm")
        name = next(wrap(report.name, body, 555), "")
        d.text((48, 123), name + ("…" if name != report.name else ""), font=body, fill="#D0DDEC")
        d.text((910, 140), datetime.now().strftime("%Y.%m.%d    %H:%M"), font=small, fill="white", anchor="rm")
        d.rounded_rectangle((36, 184, 924, 310), 26, fill="white")
        for i, (num, label) in enumerate(report.metrics()):
            x = 147 + i * 222
            if i:
                d.line((x-111, 213, x-111, 280), fill="#DFE9F2", width=2)
            d.text((x, 225), num, font=number if len(num)<8 else small, fill=[ink, cyan, pink, ink][i], anchor="mm")
            d.text((x, 274), label, font=small, fill=muted, anchor="mm")
        y = 336
        for heading, state, block, h in sheet:
            d.rounded_rectangle((36,y,924,y+h), 22, fill="white")
            color, bg = { "已点亮": (cyan, "#DCF6F1"), "未点亮": (pink, "#FFE8F0") }.get(state, (muted,"#EFF4FA"))
            if state:
                d.rounded_rectangle((748,y+21,892,y+65), 20, fill=bg)
                d.text((820,y+42),state,font=small,fill=color,anchor="mm")
            ty = y+20
            for line in heading:
                d.text((72,ty),line,font=title,fill=ink)
                ty += 43
            for line in block:
                progress = re.search(r"   (\d+)/(\d+)   (已完成|未完成|未确认)$", line)
                if progress and int(progress[2]) and body.getlength(line) < 535:
                    width = min(250, round(250 * int(progress[1]) / int(progress[2])))
                    d.rounded_rectangle((635, ty+18, 885, ty+29), 5, fill="#E4EAF2")
                    if width:
                        color = "#13B8AA" if progress[3] == "已完成" else "#5884DC"
                        d.rounded_rectangle((635, ty+18, 635+width, ty+29), 5, fill=color)
                d.text((72,ty+6),line,font=body,fill=muted)
                ty += 39
            y += h+16
        for line in foot:
            d.text((46,y+6),line,font=small,fill=muted)
            y += 34
        out = io.BytesIO()
        image.save(out, format="PNG")
        images.append(out.getvalue())
    return images
