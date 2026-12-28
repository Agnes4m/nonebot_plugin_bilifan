import asyncio
from pathlib import Path

from nonebot import get_bot

# from nonebot.adapters import Bot
from nonebot.log import logger

from .main import mains
from .settings import initialize
from .settings import load_config as load_config
from .settings import save_config as save_config

initialize()


async def auto_cup():
    try:
        config = load_config()
    except (OSError, ValueError):
        logger.warning("订阅表读取失败，跳过本次任务")
        return
    from .main import read_yaml
    from .settings import ROOT
    import random
    delay = (await read_yaml(ROOT)).get("RANDOM_DELAY", 0)
    count: dict = {}
    tasks = []

    for user_id, group_id in config.items():  # noqa: B007
        msg_path = Path(f"data/bilifan/{user_id}/login_info.txt")
        if msg_path.is_file():
            if delay > 0:
                await asyncio.sleep(random.randint(1, delay))
            task = asyncio.create_task(mains(msg_path.parent))
            tasks.append((user_id, group_id, task))
        else:
            logger.warning(f"{user_id}尚未登录，已忽略")

    messageList = []
    for user_id, group_id, task in tasks:
        try:
            message = await task
        except Exception as exc:
            logger.warning(f"单项任务失败: {type(exc).__name__}")
            continue
        messageList.append((user_id, group_id, message))

    for user_id, group_id, message in messageList:
        messageStr = "\n".join(message)
        logger.info(f"{user_id}用户自动刷牌子任务执行完成，{messageStr}")
        if group_id.startswith("group_") and len(group_id.split("_")) >= 2:
            group_num = group_id.split("_")[1]
            if group_num in count:
                count[group_num] += 1
            else:
                count[group_num] = 1
        elif user_id != group_id:
            if group_id in count:
                count[group_id] += 1
            else:
                count[group_id] = 1
        try:
            await get_bot().send_private_msg(user_id=user_id, message=messageStr)
        except Exception as e:
            logger.warning(f"{user_id}用户发送消息失败\n{e}")

    for group_num, num in count.items():
        logger.info(f"{group_num}群组自动刷牌子任务执行完成，共{num}个")
        await get_bot().send_group_msg(
            group_id=group_num,
            message=f"本群今日已完成{num}个自动刷牌子任务",
        )


def render_forward_msg(msg_list: list, uid=2711142767, name="宁宁"):
    try:
        uid = get_bot().self_id
        name = next(iter(get_bot().config.nickname))
    except Exception as e:
        logger.warning(f"获取bot信息错误\n{e}")
    forward_msg = []
    for msg in msg_list:
        forward_msg.append(
            {
                "type": "node",
                "data": {"name": str(name), "uin": str(uid), "content": msg},
            },
        )
    return forward_msg
