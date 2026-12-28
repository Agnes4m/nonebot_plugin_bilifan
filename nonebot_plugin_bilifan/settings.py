"""本地配置和订阅表。读取失败时不覆写原文件。"""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import anyio
import yaml
from nonebot.log import logger

ROOT = Path("data/bilifan")
CONFIG_PATH = ROOT / "config.yaml"
TEMPLATE = Path(__file__).with_name("users.yaml")
_sinks = {}


def save_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(text, encoding="utf8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def initialize():
    if not (ROOT / "users.yaml").exists():
        save_text(ROOT / "users.yaml", TEMPLATE.read_text("utf8"))
    if not CONFIG_PATH.exists():
        save_config({})


def load_config() -> dict[str, str]:
    if not CONFIG_PATH.exists():
        return {}
    try:
        data = yaml.safe_load(CONFIG_PATH.read_text("utf8"))
    except yaml.YAMLError as exc:
        raise ValueError("config.yaml 格式错误") from exc
    if data is None:
        return {}
    if not isinstance(data, dict) or not all(
        isinstance(v, (int, str)) for v in data.values()
    ):
        raise ValueError("config.yaml 应为用户与会话的映射")
    return {str(k): str(v) for k, v in data.items()}


def save_config(data: dict):
    save_text(CONFIG_PATH, yaml.safe_dump(data, allow_unicode=True))


def reset_settings():
    save_text(ROOT / "users.yaml", TEMPLATE.read_text("utf8"))
    save_config({})


async def read_settings(folder: Path) -> dict:
    try:
        raw = os.environ.get("USERS") if folder.resolve() == ROOT.resolve() else None
        data = (
            json.loads(raw)
            if raw
            else yaml.safe_load(
                await anyio.Path(folder / "users.yaml").read_text("utf8")
            )
        )
    except (yaml.YAMLError, json.JSONDecodeError) as exc:
        raise ValueError("配置解析失败") from exc
    if not isinstance(data, dict) or not isinstance(data.get("USERS", []), list):
        raise ValueError("users.yaml 格式错误")
    for key in (
        "LIKE_CD",
        "LIKE_NUM",
        "DANMAKU_CD",
        "DANMAKU_NUM",
        "WATCHINGLIVE",
        "SIGNINGROUP",
    ):
        value = data.get(key, 0)
        if not isinstance(value, (int, float)) or value < 0:
            raise ValueError(f"{key} 参数错误")
    for key in (
        "ASYNC",
        "DANMAKU_CHECK_LIGHT",
        "DANMAKU_CHECK_LIVE",
        "DANMAKU_CHECK_LEVEL",
        "WATCHINGALL",
        "WEARMEDAL",
        "WHACHASYNER",
    ):
        if data.get(key, 0) not in (0, 1):
            raise ValueError(f"{key} 参数错误")
    level = data.get("LEVEN", 20)
    if not isinstance(level, int) or not 20 <= level <= 120:
        raise ValueError("LEVEN 参数错误")
    log = data.get("WRITE_LOG_FILE")
    if log:
        target = (
            str(ROOT / "log/bilifan_{time:YYYY-MM-DD}.log") if log is True else str(log)
        )
        if target not in _sinks:
            _sinks[target] = logger.add(
                target,
                filter=lambda rec: (rec["name"] or "").startswith(__package__),
                diagnose=False,
                rotation="00:00",
                retention="30 days",
            )
    return data


def parse_schedule(value):
    from apscheduler.triggers.cron import CronTrigger

    if not isinstance(value, str):
        raise ValueError("缺少 CRON")
    fields = value.split()
    if len(fields) == 2:
        fields += ["*", "*", "*"]
    return CronTrigger.from_crontab(" ".join(fields))
