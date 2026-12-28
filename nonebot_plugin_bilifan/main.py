import asyncio
import itertools
from pathlib import Path

from nonebot.log import logger

from .settings import read_settings
from .src import BiliUser


async def read_yaml(msg_path: Path):
    return await read_settings(msg_path)


def build_config(users):
    config = {
        "WATCHLIVE_ORDER": users.get("WATCHLIVE_ORDER", 0),
        "LIKE_CHECK_LIGHT": users.get("LIKE_CHECK_LIGHT", 0),
        "ACTIVITY_SIGNIN": users.get("ACTIVITY_SIGNIN", 0),
        "ASYNC": users.get("ASYNC", 0),
        "LIKE_CD": users.get("LIKE_CD", 3),
        "LIKE_NUM": users.get("LIKE_NUM", 30),
        # "SHARE_CD": users.get('SHARE_CD', 2),
        "DANMAKU_CD": users.get("DANMAKU_CD", 6),
        "DANMAKU_NUM": users.get("DANMAKU_NUM", 10),
        "DANMAKU_CHECK_LIGHT": users.get("DANMAKU_CHECK_LIGHT", 0),
        "DANMAKU_CHECK_LIVE": users.get("DANMAKU_CHECK_LIVE", 0),
        "DANMAKU_CHECK_LEVEL": users.get("DANMAKU_CHECK_LEVEL", 1),
        "WATCHINGLIVE": users.get("WATCHINGLIVE", 25),
        "WATCHINGALL": users.get("WATCHINGALL", 0),
        "WEARMEDAL": users.get("WEARMEDAL", 0),
        "WHACHASYNER": users.get("WHACHASYNER", 0),
        "SIGNINGROUP": users.get("SIGNINGROUP", 0),
        "LEVEN": users.get("LEVEN", 20),
        "STOPWATCHINGTIME": None,
    }
    stoptime = users.get("STOPWATCHINGTIME", None)
    if stoptime:
        import time

        now = int(time.time())
        if isinstance(stoptime, int):
            delay = now + int(stoptime)
        else:
            delay = int(
                time.mktime(
                    time.strptime(
                        f'{time.strftime("%Y-%m-%d", time.localtime(now))} {stoptime}',
                        "%Y-%m-%d %H:%M:%S",
                    )
                )
            )
            delay = delay if delay > now else delay + 86400
        config["STOPWATCHINGTIME"] = delay
        logger.info(
            f"本轮任务将在 {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(config['STOPWATCHINGTIME']))} 结束"
        )
    return config


async def mains(msg_path):
    try:
        users = await read_yaml(msg_path)
        config = build_config(users)
    except (OSError, ValueError, TypeError):
        logger.error("用户配置无效，请检查 users.yaml")
        return ["配置读取失败，请检查 users.yaml"]
    accounts = [(i, u) for i, u in enumerate(users.get("USERS", []))
                if isinstance(u, dict) and u.get("access_key") and not u.get("is_expired")]
    if not accounts:
        return ["没有可用的用户配置"]

    async def run_account(index, user):
        client = None
        try:
            overrides = {key: user[key] for key in config if key in user}
            account_config = build_config({**users, **overrides})
            client = BiliUser(
                user["access_key"], user.get("white_uid", ""),
                user.get("banned_uid", ""), account_config,
                user.get("bili_uid", 0), index, user.get("refresh_token", ""),
            )
            await client.init()
            if client.login_expired is True or client.token_refreshed is True:
                import yaml
                from .settings import save_text
                path = msg_path / "users.yaml"
                current = yaml.safe_load(path.read_text("utf8"))
                entry = current["USERS"][index]
                if entry.get("access_key") == user["access_key"]:
                    if client.login_expired:
                        entry["is_expired"] = True
                    elif client.token_refreshed:
                        entry.update(access_key=client.access_key, refresh_token=client.refresh_token)
                    save_text(path, yaml.safe_dump(current, allow_unicode=True))
            await client.start()
            return await client.sendmsg()
        except Exception as exc:
            logger.warning(f"账号 {index+1} 任务异常：{type(exc).__name__}")
            return [f"账号 {index+1} 执行或复查失败，请检查登录状态和配置"]
        finally:
            if client is not None and not client.session.closed:
                await client.session.close()

    results = await asyncio.gather(*(run_account(i, u) for i, u in accounts))
    return list(itertools.chain.from_iterable(results))


def run(*args, **kwargs):  # noqa: ARG001
    asyncio.run(mains(Path("data/bilifan")))
    logger.info("任务结束，等待下一次执行。")
