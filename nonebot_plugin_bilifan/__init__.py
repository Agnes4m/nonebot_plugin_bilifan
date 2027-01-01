import asyncio
import shutil
from pathlib import Path
from nonebot.adapters import Message
from nonebot.params import CommandArg

# import aiohttp
from nonebot import get_driver, on_command, require
from nonebot.adapters import Event
from nonebot.log import logger
from nonebot.matcher import Matcher
from nonebot.permission import SUPERUSER
from nonebot.plugin import PluginMetadata, inherit_supported_adapters

from .login import draw_QR, get_tv_qrcode_url_and_auth_code, verify_login
from .main import mains, read_yaml
from .settings import ROOT, load_config, parse_schedule, reset_settings, save_config
from .src import BiliUser  # noqa: F401
from .utils import auto_cup

try:
    require("nonebot_plugin_apscheduler")
    from nonebot_plugin_apscheduler import scheduler
except ImportError:
    scheduler = None
require("nonebot_plugin_alconna")
from nonebot_plugin_alconna import UniMessage  # noqa: E402

logger.opt(colors=True).info(
    (
        "已检测到软依赖<y>nonebot_plugin_apscheduler</y>, <g>开启定时任务功能</g>"
        if scheduler
        else "未检测到软依赖<y>nonebot_plugin_apscheduler</y>，<r>禁用定时任务功能</r>"
    ),
)


driver = get_driver()
__version__ = "0.6.0"
__plugin_meta__ = PluginMetadata(
    name="bilifan",
    description="b站粉丝牌~",
    usage="粉丝牌状态 / 粉丝牌任务 / 今日亲密度 / 粉丝牌报告 [页码] / 开始刷牌子",
    type="application",
    homepage="https://github.com/Agnes4m/nonebot_plugin_bilifan",
    supported_adapters=inherit_supported_adapters("nonebot_plugin_alconna"),
    extra={
        "version": __version__,
        "author": "Agnes4m <Z735803792@163.com>",
    },
)

login_in = on_command("blogin", aliases={"b站登录"}, block=False)
login_del = on_command("blogin_del", aliases={"删除登录信息"}, block=False)
fan_once = on_command("bfan", aliases={"开始刷牌子", "开始粉丝牌"}, block=False)
fan_auto = on_command(
    "addfan",
    aliases={"自动刷牌子", "自动粉丝牌"},
    priority=40,
    block=False,
)
del_only = on_command("bdel", aliases={"取消自动刷牌子", "取消自动粉丝牌"}, block=False)
del_all = on_command(
    "bdel_all",
    aliases={"删除全部定时任务"},
    block=False,
    permission=SUPERUSER,
)
del_config = on_command(
    "bdel_config",
    aliases={"b站删除配置"},
    block=False,
    permission=SUPERUSER,
)


update_config = on_command(
    "bupdate_config",
    aliases={"b站更新配置", "更新插件配置"},
    block=False,
    permission=SUPERUSER,
)


@login_in.handle()
async def _(matcher: Matcher, event: Event):
    try:
        login_url, auth_code = await get_tv_qrcode_url_and_auth_code()
    except Exception:
        await matcher.finish("已超时，请稍后重试！")
    data_path = Path().joinpath(f"data/bilifan/{event.get_user_id()}")
    data_path.mkdir(parents=True, exist_ok=True)
    data = await draw_QR(login_url)
    forward_msg = "本功能会调用并保存b站登录信息的cookie,请确保你在信任本机器人主人的情况下登录,如果出现财产损失,本作者对此不负责任"
    try:
        # if isinstance(event, GroupEvent):
        #     await bot.call_api(
        #         "send_group_forward_msg", group_id=event.group_id, messages=forward_msg
        #     )
        # else:
        await UniMessage.text(forward_msg).send()
        await UniMessage.image(raw=data).send()
    except Exception:
        logger.warning("二维码可能被风控，发送链接")
        await matcher.send("将此链接复制到手机B站打开:" + login_url)
    while True:
        a = await verify_login(auth_code, data_path)
        if a:
            await matcher.send(f"登录成功！\nqq:{event.get_user_id()}\n{a}")
            break
        await matcher.finish("登录失败！")


@login_del.handle()
async def _(matcher: Matcher, event: Event):
    config = await subscriptions(matcher)
    if event.get_user_id() in config:
        del config[event.get_user_id()]
        save_config(config)
        logger.info(f"已删除{event.get_user_id()}的定时任务")
    try:
        data_path = Path().joinpath(f"data/bilifan/{event.get_user_id()}")
        shutil.rmtree(data_path)
        await matcher.finish(f"已删除{event.get_user_id()}的所有登录信息")
    except FileNotFoundError:
        await matcher.finish("你尚未登录，无法删除登录信息")


async def send_report(matcher, result):
    from .report import render

    if result.mode == "粉丝牌报告" or len(result.text()) > 350:
        sent = 0
        try:
            for image in await asyncio.to_thread(render, result):
                await UniMessage.image(raw=image).send()
                sent += 1
            return
        except Exception as exc:
            logger.warning(f"报告图片不可用，切换文字：{type(exc).__name__}")
            if sent:
                await matcher.send("部分图片发送失败，以下是本页完整文字")
    text = result.text()
    for start in range(0, len(text), 1200):
        await UniMessage.text(text[start:start + 1200]).send()


def register_report(mode):
    from .report import ReportError, query

    command = on_command(mode, block=True)

    @command.handle()
    async def show(matcher: Matcher, event: Event, args: Message = CommandArg()):
        arg = args.extract_plain_text().strip() or "1"
        if not arg.isdecimal() or len(arg) > 6 or int(arg) == 0:
            await matcher.finish(f"请输入正整数页码，例如 {mode} 2")
        uid = event.get_user_id()
        folder = ROOT / uid
        if not uid or folder.parent != ROOT or uid in (".", "..") or not (folder / "login_info.txt").is_file():
            await matcher.finish("请先发送【b站登录】")
        try:
            settings = await read_yaml(folder)
        except (ValueError, OSError):
            await matcher.finish("无法读取个人配置，请检查 users.yaml")
        accounts = [u for u in settings.get("USERS", []) if isinstance(u, dict) and u.get("access_key")]
        if not accounts:
            await matcher.finish("没有可用账号，请重新登录")
        for index, user in enumerate(accounts, 1):
            try:
                result = await query(user, mode, int(arg))
            except Exception as exc:
                logger.warning(f"勋章查询失败：{type(exc).__name__}")
                hint = str(exc) if isinstance(exc, ReportError) else "查询失败，请检查登录或稍后再试"
                await matcher.send(f"账号 {index}：{hint}")
                continue
            await send_report(matcher, result)

    return command


reports = [register_report(mode) for mode in ("粉丝牌状态", "粉丝牌任务", "今日亲密度", "粉丝牌报告")]


@fan_once.handle()
async def _(matcher: Matcher, event: Event):
    folder = ROOT / event.get_user_id()
    if not (folder / "login_info.txt").is_file():
        await matcher.finish("你尚未登录，请输入【b站登录】")
    await matcher.send("开始执行，结束后将重新查询勋章数据。")
    await matcher.finish("\n".join(await mains(folder)))


async def subscriptions(matcher: Matcher):
    try:
        return load_config()
    except (OSError, ValueError):
        await matcher.finish("无法读取 config.yaml，原文件已保留")


@fan_auto.handle()
async def subscribe(matcher: Matcher, event: Event):
    uid = event.get_user_id()
    if not (ROOT / uid / "login_info.txt").is_file():
        await matcher.finish("你尚未登录，请输入【b站登录】")
    if scheduler is None:
        await matcher.finish("定时任务插件未启用")
    try:
        trigger = await configure_schedule()
    except (OSError, ValueError, TypeError):
        await matcher.finish("定时配置无效，请检查 users.yaml")
    mapping = await subscriptions(matcher)
    existing = uid in mapping
    if not existing:
        mapping[uid] = event.get_session_id()
        save_config(mapping)
    await matcher.finish(
        f"定时任务{'已存在' if existing else '已添加'}，执行计划 {trigger}"
    )


@del_only.handle()
async def unsubscribe(matcher: Matcher, event: Event):
    mapping = await subscriptions(matcher)
    uid = event.get_user_id()
    if uid not in mapping:
        await matcher.finish("未设置定时任务")
    del mapping[uid]
    save_config(mapping)
    await matcher.finish("已取消定时任务")


@del_all.handle()
async def unsubscribe_all(matcher: Matcher):
    save_config({})
    await matcher.finish("已清空全部定时任务")


async def configure_schedule():
    users = await read_yaml(ROOT)
    trigger = parse_schedule(users.get("CRON"))
    scheduler.add_job(
        auto_cup, trigger, id="auto_cup", replace_existing=True, max_instances=1
    )
    return trigger


from . import followers


@driver.on_startup
async def on_connect():
    if scheduler is not None:
        scheduler.add_job(followers.notify, "interval", minutes=10, id="bilifan_milestones", replace_existing=True, max_instances=1, coalesce=True)
        try:
            await configure_schedule()
        except Exception as exc:
            logger.warning(f"定时任务配置失败: {type(exc).__name__}")


@del_config.handle()
async def reset(matcher: Matcher):
    reset_settings()
    await matcher.finish("已恢复默认配置并清空订阅，保留用户目录")


@update_config.handle()
async def _(matcher: Matcher, event: Event):
    """批量更新历史配置文件"""
    import shutil

    import anyio
    import yaml

    base_path = Path().joinpath("data/bilifan")
    if not base_path.exists():
        await matcher.finish("配置目录不存在")

    # 1. 首先更新全局模板文件 data/bilifan/users.yaml
    global_template_path = base_path / "users.yaml"
    plugin_template_path = Path(__file__).parent / "users.yaml"

    try:
        # 读取原有的全局模板（保存用户修改的值）
        old_global_config = None
        if global_template_path.exists():
            backup_path = base_path / "users.yaml.bak"
            shutil.copy2(global_template_path, backup_path)
            logger.info(f"已备份全局模板到: {backup_path}")

            old_global_config = yaml.safe_load(
                await anyio.Path(global_template_path).read_text("u8"),
            )

        # 读取插件目录的最新模板
        new_template_config = yaml.safe_load(
            await anyio.Path(plugin_template_path).read_text("u8"),
        )

        # 合并配置：使用新模板的结构，但保留旧模板中用户修改的值
        if old_global_config:
            for field in new_template_config:
                if field == "USERS":
                    continue  # USERS字段使用新模板的结构
                # 如果旧配置中存在该字段，保留旧值
                if field in old_global_config:
                    new_template_config[field] = old_global_config[field]

        # 保存合并后的配置到全局模板（保留用户修改的值）
        yaml_string = yaml.dump(
            new_template_config,
            allow_unicode=True,
            default_flow_style=False,
        )
        await anyio.Path(global_template_path).write_text(yaml_string, "u8")
        logger.success(f"已更新全局模板文件: {global_template_path}")
        messages = ["✓ 已更新全局模板文件（保留原有配置值）"]

        # 使用合并后的配置作为模板
        template_config = new_template_config
    except Exception as e:
        await matcher.finish(f"更新全局模板文件失败: {e}")

    updated_count = 0
    error_count = 0

    updated_count = 0
    error_count = 0

    # 3. 遍历所有用户目录，更新用户配置
    for user_dir in base_path.iterdir():
        if not user_dir.is_dir() or user_dir.name == "__pycache__":
            continue

        config_file = user_dir / "users.yaml"
        if not config_file.exists():
            continue

        try:
            # 读取配置文件
            config = yaml.safe_load(
                await anyio.Path(config_file).read_text("u8"),
            )

            if not config:
                continue

            updated = False

            # 更新用户配置字段（智能合并：只添加缺失字段）
            if (
                "USERS" in config
                and config["USERS"]
                and "USERS" in template_config
                and template_config["USERS"]
            ):
                template_user = (
                    template_config["USERS"][0] if template_config["USERS"] else {}
                )

                for user in config["USERS"]:
                    if not user:
                        continue

                    # 从模板中添加缺失的用户字段
                    for field, default_value in template_user.items():
                        if field not in user:
                            user[field] = default_value
                            updated = True

            # 更新全局配置参数（强制覆盖）
            for field in template_config:
                if field == "USERS":
                    continue
                # 强制覆盖全局配置参数
                if config.get(field) != template_config[field]:
                    config[field] = template_config[field]
                    updated = True

            # 保存配置文件
            if updated:
                yaml_string = yaml.dump(
                    config,
                    allow_unicode=True,
                    default_flow_style=False,
                )
                await anyio.Path(config_file).write_text(yaml_string, "u8")
                updated_count += 1
                messages.append(f"✓ 已更新: {user_dir.name}")
                logger.info(f"已更新配置文件: {config_file}")
            else:
                messages.append(f"○ 无需更新: {user_dir.name}")

        except Exception as e:
            error_count += 1
            messages.append(f"✗ 更新失败: {user_dir.name} - {str(e)}")
            logger.error(f"更新配置文件失败: {config_file}, 错误: {e}")

    # 生成结果消息
    result_msg = f"批量更新完成！\n成功: {updated_count} 个\n失败: {error_count} 个\n"

    if messages:
        result_msg += "\n详细信息:\n" + "\n".join(messages[:10])
        if len(messages) > 10:
            result_msg += f"\n... 还有 {len(messages) - 10} 条"

    await matcher.finish(result_msg)
