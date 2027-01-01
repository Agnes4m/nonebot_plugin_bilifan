"""从 devbot 虚拟环境单独运行。所有数据和网络响应均在本地模拟。"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import nonebot
from nonebot.adapters.onebot.v11 import Adapter


def setUpModule():
    work = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(work.cleanup)
    unittest.addModuleCleanup(os.chdir, Path.cwd())
    os.chdir(work.name)
    nonebot.init(localstore_use_cwd=True)
    nonebot.get_driver().register_adapter(Adapter)
    plugin = nonebot.load_plugin("nonebot_plugin_bilifan")
    if (
        plugin is None
        or Path(plugin.module.__file__).resolve().parent
        != Path(__file__).resolve().parent / "nonebot_plugin_bilifan"
    ):
        raise AssertionError("未加载本地插件")


class LocalTests(unittest.IsolatedAsyncioTestCase):
    async def test_public_stats(self):
        from nonebot_plugin_bilifan import followers as f
        from unittest.mock import AsyncMock
        with patch.object(f, "fetch", AsyncMock(side_effect=[100,105,None])) as fetch:
            await f.get("123")
            assert (await f.get("123"))["count"] == 100
            fetch.assert_awaited_once()
            data=f.read()
            data["counts"]["123"]["time"]=0
            f.save(data)
            row=await f.get("123")
            assert "+5" in f.Panel([("123",row)]).text()
            assert await f.get("456") is None

    async def test_config(self):
        from nonebot_plugin_bilifan import settings

        settings.save_config({123: 456})
        self.assertEqual(settings.load_config(), {"123": "456"})
        settings.save_config({})
        self.assertEqual(settings.load_config(), {})

    async def test_bad_file(self):
        from nonebot_plugin_bilifan import settings

        settings.CONFIG_PATH.write_text("[", encoding="utf8")
        with self.assertRaises(ValueError):
            settings.load_config()
        self.assertEqual(settings.CONFIG_PATH.read_text("utf8"), "[")

    async def test_no_exit(self):
        from nonebot_plugin_bilifan.main import read_yaml

        with patch.dict(os.environ, {"USERS": ""}):
            Path("users.yaml").write_text("LEVEN: 1", encoding="utf8")
            with self.assertRaises(ValueError):
                await read_yaml(Path("."))
            Path("users.yaml").write_text("USERS: []", encoding="utf8")
            self.assertEqual(await read_yaml(Path(".")), {"USERS": []})

    async def test_empty_settings(self):
        from nonebot_plugin_bilifan.main import mains

        with patch.dict(os.environ, {"USERS": ""}):
            Path("users.yaml").write_text("USERS: []", encoding="utf8")
            self.assertEqual(await mains(Path(".")), ["没有可用的用户配置"])

    async def test_reset(self):
        from nonebot_plugin_bilifan import settings

        marker = settings.ROOT / "user" / "marker"
        marker.parent.mkdir()
        marker.write_text("keep", encoding="utf8")
        settings.reset_settings()
        self.assertTrue(marker.is_file())
        self.assertEqual(settings.load_config(), {})

    async def test_cron(self):
        from nonebot_plugin_bilifan import settings

        with patch.dict(os.environ, {"USERS": ""}):
            config = await settings.read_settings(settings.ROOT)
        settings.parse_schedule(config["CRON"])
        self.assertEqual(
            str(settings.parse_schedule("5  10")),
            str(settings.parse_schedule("5 10 * * *")),
        )
        for invalid in (None, "5", "60 25", "* * *"):
            with self.assertRaises(ValueError):
                settings.parse_schedule(invalid)


    async def test_group_results(self):
        from unittest.mock import AsyncMock, MagicMock
        from nonebot_plugin_bilifan.src.user import BiliUser
        from nonebot_plugin_bilifan.src.api import BiliApi

        client = object.__new__(BiliUser)
        client.mid, client.name, client.access_key = 1, "test", "dummy"
        client.config = {"SIGNINGROUP": 1}
        session = MagicMock()
        client.api = BiliApi(client, session)
        response = session.get.return_value.__aenter__.return_value
        response.status = 200
        groups = [{"group_id": i, "owner_uid": i} for i in range(1, 4)]
        for codes, expected in [((0, 1), "1/2"), ((1, 1), "0/2"), ((0, 0), "2/2")]:
            client.message, client.errmsg = [], []
            response.json = AsyncMock(side_effect=[
                {"code": 0, "data": {"list": groups}},
                *[{"code": code, "data": None} for code in codes],
            ])
            with patch("asyncio.sleep", new_callable=AsyncMock):
                await client.signInGroups()
            self.assertIn(expected, client.message[0])
            self.assertIn("跳过 1", client.message[0])
            self.assertEqual(len(client.errmsg), sum(codes))
        client.message, client.errmsg = [], []
        response.json = AsyncMock(return_value={"code": 0, "data": None})
        await client.signInGroups()
        self.assertFalse(client.message)
        self.assertIn("列表读取中断", client.errmsg[0])

    async def test_duplicate_medal(self):
        from types import SimpleNamespace
        from nonebot_plugin_bilifan.src.user import BiliUser

        async def rows():
            for room in (0, 123, 123):
                yield {
                    "medal": {"target_id": 9, "level": 2, "today_feed": 0},
                    "room_info": {"room_id": room},
                }

        client = object.__new__(BiliUser)
        client.api = SimpleNamespace(getFansMedalandRoomID=rows)
        client.medals, client.medalsOthers, client.medalsNeedDo = [], [], []
        client.config = {"LEVEN": 20}
        client.whiteList, client.bannedList = [0], [0]
        await client.getMedals()
        self.assertEqual(len(client.medals), 1)
        self.assertEqual(len(client.medalsNeedDo), 1)

    async def test_medal_summary(self):
        from unittest.mock import AsyncMock
        from nonebot_plugin_bilifan.src.user import BiliUser

        client = object.__new__(BiliUser)
        client.name, client.isLogin = "test", True
        client.message, client.errmsg = [], []
        client.getMedals, client.session = AsyncMock(), AsyncMock()
        client.medals = [
            {"medal": {"is_lighted": 1, "today_feed": 0}},
            {"medal": {"is_lighted": 0, "today_feed": 42}, "anchor_info": {"nick_name": "A"}},
            {"medal": {}},
        ]
        report = " ".join(await client.sendmsg())
        self.assertIn("已点亮 1，未点亮 1，状态未知 1", report)
        self.assertIn("合计 42", report)
        self.assertNotIn("预计", report)


    async def test_snapshot_page_and_fallback(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from nonebot_plugin_bilifan import report, send_report, UniMessage
        client = SimpleNamespace(name="测试", medals=[
            {"medal": {"target_id": i, "level": 20, "is_lighted": i % 2, "today_feed": i}}
            for i in range(8)
        ], api=AsyncMock())
        client.api.medal_tasks.side_effect = [
            TimeoutError(), {"free_intimacy": 7, "reach_free_intimacy_limit": True,
                             "task_info": [{"jump_type": "like", "sub_title": "每日上限 3/10", "is_done": False}]}
        ]
        view = await report.snapshot(client, "粉丝牌报告", 2)
        self.assertEqual(len(view.rows), 2)
        self.assertEqual(sum(view.feeds), 28)
        self.assertEqual(client.api.medal_tasks.await_count, 2)
        for label in ("3/10", "未完成", "已达储蓄上限", "详情未确认"):
            self.assertIn(label, view.text())
        with self.assertRaises(report.ReportError):
            await report.snapshot(client, "粉丝牌任务", 3)
        with patch.object(report, "render", side_effect=OSError), patch.object(UniMessage, "send", new_callable=AsyncMock) as send:
            await send_report(AsyncMock(), view)
            send.assert_awaited_once()

    async def test_pil_pages(self):
        from io import BytesIO
        from PIL import Image
        from nonebot_plugin_bilifan import report
        try:
            report.font_file()
        except OSError:
            self.skipTest("缺少中文字体")
        view = report.Report("昵称" * 45, "粉丝牌报告", 1, 1, 6, 2, 1, [1,2],
                             [("测试" * 50, "已点亮", ["观看进度 " * 10] * 14)] * 6)
        images = report.render(view)
        self.assertGreater(len(images), 1)
        for raw in images:
            with Image.open(BytesIO(raw)) as image:
                self.assertEqual(image.width, 960)
                self.assertLess(image.height, 2800)
                image.verify()

    async def test_readonly(self):
        from unittest.mock import AsyncMock, patch
        from nonebot_plugin_bilifan import report
        with patch.object(report, "BiliUser") as cls:
            client = cls.return_value
            client.api.loginVerift = AsyncMock(return_value={"mid": 123, "name": "x"})
            client.getMedals = AsyncMock()
            client.medals = []
            client.session.close = AsyncMock()
            view = await report.query({"access_key": "dummy"}, "粉丝牌状态", 1)
            self.assertEqual(view.total, 0)
            client.start.assert_not_called()
            client.session.close.assert_awaited_once()

    async def test_task_recheck(self):
        from unittest.mock import AsyncMock
        from nonebot_plugin_bilifan.src import BiliUser
        from nonebot_plugin_bilifan.main import build_config
        client = object.__new__(BiliUser)
        client.isLogin = True
        client.config = build_config({"LEVEN": 120})
        client.api = AsyncMock()
        client.message, client.errmsg = [], []
        client.medals = [
            {"medal": {"target_id": i, "level": 1, "today_feed": 0, "medal_id": i, "is_lighted": 1},
             "room_info": {"living_status": 1}, "anchor_info": {"nick_name": "A"}}
            for i in range(1,5)
        ]
        client.medalsNeedDo, client.medalsOthers = client.medals.copy(), []
        client.like_v3 = AsyncMock()
        client.watchinglive = AsyncMock()
        client.sendDanmaku = AsyncMock()
        client.signInGroups = AsyncMock()
        completed = {"task_info": [{"jump_type":"like", "is_done":True}]}
        client.api.medal_tasks.side_effect = [
            TimeoutError(), {"reach_free_intimacy_limit": True}, completed,
            {"task_info": [{"jump_type":"like", "is_done":False}]}, completed]
        await client.start()
        client.like_v3.assert_awaited_once_with([client.medals[3]])
        client.watchinglive.assert_not_awaited()
        client.sendDanmaku.assert_not_awaited()
        client.medals[3]["medal"]["today_feed"] = 3
        await client.verify_results()
        self.assertIn("已完成 1/1", client.message[-1])
        self.assertIn("+3", client.message[-2])

    async def test_isolated_accounts(self):
        from unittest.mock import AsyncMock, MagicMock
        from nonebot_plugin_bilifan import main
        one, two = MagicMock(), MagicMock()
        for client in (one, two):
            client.session.closed = False
            client.session.close = AsyncMock()
            client.init = AsyncMock()
            client.start = AsyncMock()
            client.sendmsg = AsyncMock(return_value=["其他账号正常"])
        one.init.side_effect = RuntimeError("dummy-secret")
        config = {"USERS":[{"access_key":"dummy1"},{"access_key":"dummy2"}]}
        with patch.object(main, "read_yaml", AsyncMock(return_value=config)), patch.object(main, "BiliUser", side_effect=[one,two]):
            result = await main.mains(Path("."))
        self.assertIn("其他账号正常", result)
        self.assertNotIn("dummy-secret", str(result))
        one.session.close.assert_awaited_once()
        two.session.close.assert_awaited_once()

    async def test_user_config_scope(self):
        from nonebot_plugin_bilifan.settings import read_settings
        user = Path("personal")
        user.mkdir()
        (user / "users.yaml").write_text("USERS: []", encoding="utf8")
        with patch.dict(os.environ, {"USERS": '{"USERS":[{"access_key":"other"}]}'}):
            self.assertEqual((await read_settings(user))["USERS"], [])


    async def test_account_overrides(self):
        from unittest.mock import AsyncMock, MagicMock
        from nonebot_plugin_bilifan import main

        client = MagicMock()
        client.init = AsyncMock()
        client.start = AsyncMock()
        client.sendmsg = AsyncMock(return_value=["ok"])
        config = {"WATCHLIVE_ORDER": 2, "USERS": [
            {"access_key": "old", "is_expired": True},
            {"access_key": "test", "bili_uid": 8, "LIKE_CHECK_LIGHT": 1},
        ]}
        with patch.object(main, "read_yaml", AsyncMock(return_value=config)), patch.object(
            main, "BiliUser", return_value=client
        ) as constructor:
            self.assertEqual(await main.mains(Path(".")), ["ok"])
        constructor.assert_called_once()
        args = constructor.call_args.args
        self.assertEqual(args[3]["WATCHLIVE_ORDER"], 2)
        self.assertEqual(args[3]["LIKE_CHECK_LIGHT"], 1)
        self.assertEqual(args[4:6], (8, 1))

    async def test_release_resources(self):
        from nonebot_plugin_bilifan import __version__, settings, update_config
        import yaml

        self.assertTrue(update_config.handlers)
        self.assertEqual(__version__, "0.6.0")
        template = yaml.safe_load(settings.TEMPLATE.read_text("utf8"))
        for user in template["USERS"]:
            self.assertFalse(user.get("access_key"))
            self.assertFalse(user.get("refresh_token"))
        self.assertTrue((Path(__file__).parent / "res/report.png").is_file())


if __name__ == "__main__":
    unittest.main()
