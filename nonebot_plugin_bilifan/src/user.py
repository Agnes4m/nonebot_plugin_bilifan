import asyncio
import time
import uuid

from aiohttp import ClientSession, ClientTimeout
from loguru import logger
from nonebot.log import logger as log

global user


class BiliUser:
    def __init__(
        self,
        access_token: str,
        whiteUIDs: str = "",
        bannedUIDs: str = "",
        config: dict = {},  # noqa: B006
        bili_uid: int = 0,
        user_index: int = -1,
        refresh_token: str = "",
    ):
        from .api import BiliApi

        self.mid, self.name = 0, ""
        self.access_key = access_token  # 登录凭证
        self.refresh_token = refresh_token  # 刷新令牌
        self.bili_uid = bili_uid  # B站用户UID
        self.user_index = user_index  # 用户在配置文件中的索引
        try:
            self.whiteList = [
                int(x if x else 0) for x in str(whiteUIDs).split(",")
            ]  # 白名单UID
            self.bannedList = [
                int(x if x else 0) for x in str(bannedUIDs).split(",")
            ]  # 黑名单
        except ValueError:
            raise ValueError("白名单或黑名单格式错误")  # noqa: B904

        self.config = config
        self.medals = []  # 用户所有勋章
        self.medalsNeedDo = []  # 用户所有勋章，需要进行任务的
        self.medalsOthers = []  # 剩余勋章，仅观看直播

        self.session = ClientSession(timeout=ClientTimeout(total=3))
        self.api = BiliApi(self, self.session)

        self.retryTimes = 0  # 任务重试次数
        self.maxRetryTimes = 10  # 最大重试次数
        self.message = []
        self.errmsg = ["错误日志："]
        self.uuids = [str(uuid.uuid4()) for _ in range(2)]
        self.isLogin = False
        self.login_expired = False  # 登录是否过期
        self.token_refreshed = False  # token是否已刷新

    async def loginVerify(self) -> bool:
        """
        登录验证
        """
        from .api import BiliApiError
        try:
            loginInfo = await self.api.loginVerift()
        except BiliApiError as exc:
            if exc.code not in (-101,):
                raise
            return False
        self.mid, self.name = loginInfo["mid"], loginInfo["name"]
        self.log = logger.info(f"b站名称：{self.name}")
        if loginInfo["mid"] == 0:
            self.isLogin = False
            return False
        if self.config.get("WEARMEDAL"):
            user_info = await self.api.getUserInfo()
            if user_info.get("medal"):
                detail = await self.api.getMedalsInfoByUid(user_info["medal"]["target_id"])
                if detail.get("has_fans_medal"):
                    self.initialMedal = detail["my_fans_medal"]
        self.log = logger.success(str(loginInfo["mid"]) + " 登录成功")
        self.isLogin = True
        return True

    async def doSign(self):
        try:
            signInfo = await self.api.doSign()
            log.success(
                "签到成功,本月签到次数: {}/{}".format(
                    signInfo["hadSignDays"],
                    signInfo["allDays"],
                ),
            )
            self.message.append(
                f"【{self.name}】 签到成功,本月签到次数: {signInfo['hadSignDays']}/{signInfo['allDays']}",
            )
        except Exception as e:
            log.error(e)
            self.errmsg.append(f"【{self.name}】" + str(e))
        userInfo = await self.api.getUserInfo()
        log.info(
            "当前用户UL等级: {} ,还差 {} 经验升级".format(
                userInfo["exp"]["user_level"],
                userInfo["exp"]["unext"],
            ),
        )
        self.message.append(
            f"【{self.name}】 UL等级: {userInfo['exp']['user_level']} ,还差 {userInfo['exp']['unext']} 经验升级",
        )

    async def getMedals(self):
        """
        获取用户勋章
        """
        self.medals.clear()
        self.medalsNeedDo.clear()
        self.medalsOthers.clear()
        seen = set()
        async for medal in self.api.getFansMedalandRoomID():  # type: ignore
            if not isinstance(medal, dict):
                continue
            info = medal.get("medal")
            room = medal.get("room_info")
            if not isinstance(info, dict) or not isinstance(room, dict) or not room.get("room_id"):
                continue
            target = info.get("target_id")
            if not target or target in seen:
                continue
            if self.whiteList != [0]:
                if target not in self.whiteList:
                    continue
            elif target in self.bannedList:
                continue
            seen.add(target)
            self.medals.append(medal)
            level = info.get("level")
            if type(level) is int and level < self.config["LEVEN"]:
                self.medalsNeedDo.append(medal)
            else:
                self.medalsOthers.append(medal)

        # 根据 WATCHLIVE_ORDER 配置对 medalsNeedDo 排序
        order = self.config.get("WATCHLIVE_ORDER", 0)
        if order == 1:
            self.medalsNeedDo.sort(key=lambda m: m["medal"]["level"], reverse=True)
            log.info("观看直播顺序：高等级优先")
        elif order == 2:
            self.medalsNeedDo.sort(key=lambda m: m["medal"]["level"])
            log.info("观看直播顺序：低等级优先")
        elif order == 3:
            self.medalsNeedDo.sort(
                key=lambda m: m["medal"].get("next_intimacy", 0)
                - m["medal"].get("intimacy", 0)
            )
            log.info("观看直播顺序：即将升级优先（距升级亲密度差值升序）")
        elif order == 4:
            self.medalsNeedDo.sort(
                key=lambda m: m["medal"].get("next_intimacy", 0)
                - m["medal"].get("intimacy", 0),
                reverse=True,
            )
            log.info("观看直播顺序：不即将升级优先（距升级亲密度差值降序）")
        else:
            import random as _random

            _random.shuffle(self.medalsNeedDo)
            log.info("观看直播顺序：随机")

    async def like_v3(self, failedMedals: list = []):  # noqa: B006
        if self.config["LIKE_CD"] == 0:
            log.info("点赞任务已关闭")
            return
        try:
            if not failedMedals:
                failedMedals = self.medals
            if not self.config["ASYNC"]:
                log.info("同步点赞任务开始....")
                for index, medal in enumerate(failedMedals):
                    i = 0
                    for i in range(self.config["LIKE_NUM"]):
                        tasks = []
                        (
                            tasks.append(
                                self.api.likeInteractV3(
                                    medal["room_info"]["room_id"],
                                    medal["medal"]["target_id"],
                                    self.mid,
                                )
                            )
                            if self.config["LIKE_CD"]
                            else ...
                        )
                        try:
                            await asyncio.gather(*tasks)
                        except Exception:
                            self.errmsg.append(f"{medal['anchor_info']['nick_name']} 点赞未确认")
                            break
                        await asyncio.sleep(self.config["LIKE_CD"])
            else:
                log.info("异步点赞任务开始....")
                for i in range(self.config["LIKE_NUM"]):
                    allTasks = []
                    medal = {}
                    for medal in failedMedals:
                        (
                            allTasks.append(
                                self.api.likeInteractV3(
                                    medal["room_info"]["room_id"],
                                    medal["medal"]["target_id"],
                                    self.mid,
                                )
                            )
                            if self.config["LIKE_CD"]
                            else ...
                        )
                    results = await asyncio.gather(*allTasks, return_exceptions=True)
                    if any(isinstance(result, Exception) for result in results):
                        self.errmsg.append("部分点赞未确认，停止本轮点赞")
                        break
                    await asyncio.sleep(self.config["LIKE_CD"])

            await asyncio.sleep(10)
            log.success("点赞任务完成")
            # finallyMedals = [
            #     medal
            #     for medal in self.medals
            #     if medal["medal"]["today_feed"] >= 100
            # ]
            # msg = "20级以下牌子共 {} 个,完成点赞任务 {} 个".format(
            #     len(self.medals),
            #     len(finallyMedals),
            # )
            # log.info(msg)
        except Exception:
            log.exception("点赞任务异常")
            self.errmsg.append(f"【{self.name}】 点赞任务异常,请检查日志")

    async def sendDanmaku(self, candidates):
        """
        每日弹幕打卡
        """
        if not self.config["DANMAKU_CD"]:
            log.info("弹幕任务关闭")
            return
        # 计算实际执行的长度
        filtered_medals = [
            medal
            for medal in candidates
            if not (
                self.config["DANMAKU_CHECK_LIGHT"] and medal["medal"]["is_lighted"] == 1
            )
            and not (
                not self.config["DANMAKU_CHECK_LEVEL"]
                and medal["medal"]["level"] > self.config["LEVEN"]
            )
        ]
        filtered_medals_length = len(filtered_medals)
        log.info(
            "弹幕打卡任务开始....(预计 {} 秒完成)".format(
                filtered_medals_length
                * self.config["DANMAKU_CD"]
                * self.config["DANMAKU_NUM"]
            ),
        )
        n = 0
        successnum = 0
        for medal in candidates:
            n += 1
            if self.config["DANMAKU_CHECK_LIGHT"] and medal["medal"]["is_lighted"] == 1:
                log.info(
                    "{} 房间已点亮，跳过".format(medal["anchor_info"]["nick_name"]),
                )
                continue
            if (
                self.config["DANMAKU_CHECK_LIVE"]
                and medal["room_info"]["living_status"] == 1
            ):
                log.info(
                    "{} 房间正在直播，跳过".format(medal["anchor_info"]["nick_name"]),
                )
                continue
            if (
                not self.config["DANMAKU_CHECK_LEVEL"]
                and medal["medal"]["level"] > self.config["LEVEN"]
            ):
                log.info(
                    "{} 房间已满级，跳过".format(medal["anchor_info"]["nick_name"]),
                )
                continue
            if self.config["WEARMEDAL"]:
                try:
                    await self.api.wearMedal(medal["medal"]["medal_id"])
                except Exception:
                    self.errmsg.append("佩戴失败，已跳过该房间")
                    continue
            i = 0
            fail_count = 0  # 记录当前i的连续失败次数
            total = self.config["DANMAKU_NUM"]

            while i < total:
                try:
                    danmaku = await self.api.sendDanmaku(medal["room_info"]["room_id"])
                    log.info(
                        "{} 房间弹幕打卡({}/{})成功: {} ({}/{})".format(
                            medal["anchor_info"]["nick_name"],
                            i + 1,
                            total,
                            danmaku,
                            n,
                            len(candidates),
                        )
                    )
                    i += 1  # 成功时i增加
                    fail_count = 0  # 重置失败计数
                except Exception as e:
                    fail_count += 1
                    if fail_count >= 3:
                        log.error(
                            "{} 房间弹幕打卡({}/{})失败已达三次，跳过: {}".format(
                                medal["anchor_info"]["nick_name"],
                                i + 1,
                                total,
                                e,
                            )
                        )
                        self.errmsg.append(
                            f"【{self.name}】 {medal['anchor_info']['nick_name']} 房间弹幕打卡失败（{type(e).__name__}）"
                        )
                        i += 1  # 失败三次后跳过当前i
                        fail_count = 0  # 重置失败计数
                    else:
                        log.error(
                            "{} 房间弹幕打卡({}/{})失败，将重试: {}".format(
                                medal["anchor_info"]["nick_name"],
                                i + 1,
                                total,
                                e,
                            )
                        )
                        # 不增加i，下次循环重试当前i
                finally:
                    await asyncio.sleep(self.config["DANMAKU_CD"])
            successnum += 1

        if hasattr(self, "initialMedal"):
            (
                (await self.api.wearMedal(self.initialMedal["medal_id"]))
                if self.config["WEARMEDAL"]
                else ...
            )
        log.success("弹幕流程结束，已处理房间")
        self.message.append(
            f"【{self.name}】 弹幕流程结束，已处理房间 {successnum}/{filtered_medals_length}/{len(candidates)}"
        )

    async def init(self):
        if not await self.loginVerify():
            # 登录失败，尝试使用refresh_token刷新
            if self.refresh_token:
                log.info("登录验证失败，尝试使用refresh_token刷新access_key")
                try:
                    from ..login import refresh_access_key

                    new_access_key, new_refresh_token = await refresh_access_key(
                        self.refresh_token, self.access_key
                    )
                    self.access_key = new_access_key
                    self.refresh_token = new_refresh_token
                    self.token_refreshed = True
                    log.success("access_key刷新成功，重新验证登录")

                    # 重新验证登录
                    verified = await self.loginVerify()
                except Exception as e:
                    log.error(f"刷新失败: {type(e).__name__}")
                else:
                    if verified:
                        # 查询异常不应被误判成登录过期，保留本轮已更新的账号配置。
                        try:
                            await self.getMedals()
                        except Exception:
                            self.isLogin = False
                            self.errmsg.append("勋章面板暂时不可用，请稍后再试")
                        return

            log.error("登录失败，请重新登录")
            self.errmsg.append("登录失败 可能是登录已过期 , 请发送【b站登录】重新登录")
            self.login_expired = True  # 标记登录已过期
            await self.session.close()
        else:
            # await self.doSign()
            await self.getMedals()

    async def start(self):
        if not self.isLogin:
            return
        self.before = self.daily_values()
        self.checked = {}
        pending = {"like": [], "sendDanmu": [], "watchLive": []}
        unknown = capped = 0
        for item in self.medals:
            info = item["medal"]
            uid = info["target_id"]
            if type(info.get("level")) is not int:
                unknown += 1
                continue
            above_limit = info["level"] >= self.config["LEVEN"]
            if above_limit and not self.config["WATCHINGALL"]:
                continue
            if not any(self.config[k] for k in ("LIKE_CD", "DANMAKU_CD", "WATCHINGLIVE")):
                break
            try:
                detail = await self.api.medal_tasks(uid)
                tasks = detail.get("task_info")
                if detail.get("reach_free_intimacy_limit") is True:
                    capped += 1
                    continue
                if not isinstance(tasks, list) or not tasks:
                    unknown += 1
                    continue
                if not (item.get("anchor_info") or {}).get("nick_name"):
                    unknown += 1
                    continue
                for key in pending:
                    if key == "like" and self.config.get("LIKE_CHECK_LIGHT") and info.get("is_lighted") not in (False, "0"):
                        continue
                    if above_limit and key != "watchLive":
                        continue
                    if any(isinstance(t, dict) and t.get("jump_type") == key
                           and t.get("is_done") is False for t in tasks):
                        if key == "sendDanmu" and (
                            "is_lighted" not in info or "living_status" not in item["room_info"]
                            or (self.config["WEARMEDAL"] and not info.get("medal_id"))
                            or (self.config["DANMAKU_CHECK_LIGHT"] and info["is_lighted"])
                            or (self.config["DANMAKU_CHECK_LIVE"] and item["room_info"]["living_status"] == 1)
                        ):
                            continue
                        pending[key].append(item)
            except Exception:
                unknown += 1
        self.message.append(f"储蓄已满跳过 {capped} 枚，详情未确认跳过 {unknown} 枚")
        self.medalsNeedDo = [m for m in self.medalsNeedDo if m in pending["watchLive"]]
        self.medalsOthers = [m for m in self.medalsOthers if m in pending["watchLive"]]
        jobs = [self.signInGroups()]
        if self.config.get("ACTIVITY_SIGNIN"):
            jobs.append(self.doActivitySignIn())
        if pending["like"] and self.config["LIKE_CD"]:
            jobs.append(self.like_v3(pending["like"]))
        if pending["sendDanmu"] and self.config["DANMAKU_CD"]:
            jobs.append(self.sendDanmaku(pending["sendDanmu"]))
        if self.medalsNeedDo or (self.medalsOthers and self.config["WATCHINGALL"]):
            jobs.append(self.watchinglive())
        for key, setting in (("like","LIKE_CD"), ("sendDanmu","DANMAKU_CD"), ("watchLive","WATCHINGLIVE")):
            if self.config[setting]:
                for item in pending[key]:
                    self.checked.setdefault(item["medal"]["target_id"], set()).add(key)
        results = await asyncio.gather(*jobs, return_exceptions=True)
        if any(isinstance(result, Exception) for result in results):
            self.errmsg.append("部分任务异常，请以复查结果为准")

    def daily_values(self):
        return {m["medal"]["target_id"]: m["medal"]["today_feed"] for m in self.medals
                if type(m["medal"].get("today_feed")) is int}

    async def verify_results(self):
        after = self.daily_values()
        keys = self.before.keys() & after.keys()
        if keys:
            change = sum(after[k] - self.before[k] for k in keys)
            self.message.append(f"本轮日累计变化 {change:+d}（同一批 {len(keys)} 枚，含其他来源，跨日会重置）")
        done = total = unknown = 0
        for uid, actions in self.checked.items():
            total += len(actions)
            try:
                data = await self.api.medal_tasks(uid)
                states = {t["jump_type"]: t.get("is_done") for t in data["task_info"]}
            except Exception:
                states = {}
            for action in actions:
                done += states.get(action) is True
                unknown += type(states.get(action)) is not bool
        if total:
            self.message.append(f"本轮待办复查：已完成 {done}/{total}，未完成 {total-done-unknown}，未确认 {unknown}")

    async def sendmsg(self):
        if not self.isLogin:
            await self.session.close()
            return self.message + self.errmsg
        await self.getMedals()
        if hasattr(self, "before"):
            await self.verify_results()
        unlit = []
        unknown = 0
        values = []
        for item in self.medals:
            medal = item["medal"]
            if medal.get("is_lighted") in (0, "0"):
                unlit.append((item.get("anchor_info") or {}).get("nick_name") or "未知主播")
            elif medal.get("is_lighted") not in (1, "1"):
                unknown += 1
            feed = medal.get("today_feed")
            if type(feed) is int and feed >= 0:
                values.append(feed)
        count = len(self.medals)
        self.message.append(
            f"【{self.name}】筛选后共 {count} 枚，已点亮 {count - len(unlit) - unknown}，"
            f"未点亮 {len(unlit)}，状态未知 {unknown}"
        )
        if unlit:
            suffix = "等" if len(unlit) > 5 else ""
            self.message.append("未点亮：" + "、".join(unlit[:5]) + suffix)
        if values:
            self.message.append(
                f"今日亲密度合计 {sum(values)}（{len(values)}/{count} 枚有数据，含其他来源）"
            )

        if hasattr(self, "initialMedal"):
            try:
                initialMedalInfo = await self.api.getMedalsInfoByUid(self.initialMedal["target_id"])
            except Exception:
                initialMedalInfo = {}
                self.errmsg.append("佩戴勋章详情未确认")
            if initialMedalInfo and initialMedalInfo.get("has_fans_medal"):
                initialMedal = initialMedalInfo["my_fans_medal"]
                self.message.append(
                    f"【当前佩戴】「{initialMedal['medal_name']}」({initialMedal['target_name']}) {initialMedal['level']} 级 "
                )
                if initialMedal.get("today_feed") is not None:
                    self.message.append(
                        f"今日亲密度 {initialMedal['today_feed']}（结算可能延迟）"
                    )
                current = initialMedal.get("intimacy")
                target = initialMedal.get("next_intimacy")
                if isinstance(current, int) and isinstance(target, int) and target > current:
                    self.message.append(f"距下一级还需 {target - current} 亲密度")
        await self.session.close()
        return self.message + (self.errmsg if len(self.errmsg) > 1 else []) + ["---"]

    async def watchinglive(self):
        if not self.config["WATCHINGLIVE"]:
            log.info("每日观看直播任务关闭")
            return
        HEART_MAX = self.config["WATCHINGLIVE"]
        log.info(
            f"预计共需运行{HEART_MAX*len(self.medalsNeedDo)+5*self.config['WATCHINGALL']*len(self.medalsOthers)}分钟"
        )
        n = 0
        for medal in self.medalsNeedDo:
            n += 1
            for heartNum in range(1, HEART_MAX + 1):
                if self.config["STOPWATCHINGTIME"]:
                    if int(time.time()) >= self.config["STOPWATCHINGTIME"]:
                        log.info("已到设置的时间，自动停止直播任务")
                        return
                tasks = []
                tasks.append(
                    self.api.heartbeat(
                        medal["room_info"]["room_id"], medal["medal"]["target_id"]
                    )
                )
                try:
                    await asyncio.gather(*tasks)
                except Exception:
                    self.errmsg.append(f"{medal['anchor_info']['nick_name']} 观看结果未确认")
                    break
                if heartNum % 5 == 0:
                    log.info(
                        f"{medal['anchor_info']['nick_name']} 第{heartNum}次心跳包已发送（{n}/{len(self.medalsNeedDo)}）",
                    )
                await asyncio.sleep(60)
        log.success(f"每日{HEART_MAX}分钟任务完成")
        if not self.config["WATCHINGALL"]:
            log.info(f"大于等于{self.config['LEVEN']}级每日观看直播任务关闭")
            return
        n = 0
        for medal in self.medalsOthers:
            n += 1
            for heartNum in range(5):
                if self.config["STOPWATCHINGTIME"]:
                    if int(time.time()) >= self.config["STOPWATCHINGTIME"]:
                        log.info("已到设置的时间，自动停止直播任务")
                        return
                tasks = []
                tasks.append(
                    self.api.heartbeat(
                        medal["room_info"]["room_id"], medal["medal"]["target_id"]
                    )
                )
                try:
                    await asyncio.gather(*tasks)
                except Exception:
                    self.errmsg.append(f"{medal['anchor_info']['nick_name']} 观看结果未确认")
                    break
                await asyncio.sleep(60)
            log.info(
                f"{medal['anchor_info']['nick_name']} 5次心跳包已发送（{n}/{len(self.medalsOthers)}）"
            )
        log.success(f"大于等于{self.config['LEVEN']}级每日观看任务完成")

    async def doActivitySignIn(self):
        """
        活动签到
        """
        if not self.config["ACTIVITY_SIGNIN"]:
            log.info("活动签到任务已关闭")
            return
        log.info("活动签到任务开始")
        n = 0
        for medal in self.medals:
            ruid = medal["medal"]["target_id"]
            nick_name = medal["anchor_info"]["nick_name"]
            try:
                await self.api.doActivitySignIn(ruid)
                log.success(f"{nick_name} 活动签到成功")
                n += 1
            except Exception as e:
                log.error(f"{nick_name} 活动签到失败: {type(e).__name__}")
                self.errmsg.append(f"【{self.name}】 {nick_name} 活动签到失败: {type(e).__name__}")
            await asyncio.sleep(self.config["ACTIVITY_SIGNIN"])
        if n:
            log.success(f"活动签到任务完成 {n}/{len(self.medals)}")
            self.message.append(
                f"【{self.name}】 活动签到任务完成 {n}/{len(self.medals)}"
            )
        else:
            log.warning("活动签到任务未完成任何签到")

    async def signInGroups(self):
        if not self.config["SIGNINGROUP"]:
            log.info("应援团签到任务关闭")
            return
        log.info("应援团签到任务开始")
        from .api import BiliApiError

        def reason(exc):
            if isinstance(exc, BiliApiError):
                return f"返回码 {exc.code}"
            return type(exc).__name__

        total = success = skipped = 0
        try:
            async for group in self.api.getGroups():
                if group["owner_uid"] == self.mid:
                    skipped += 1
                    continue
                if total:
                    await asyncio.sleep(self.config["SIGNINGROUP"])
                total += 1
                try:
                    await self.api.signInGroups(group["group_id"], group["owner_uid"])
                except Exception as exc:
                    name = group.get("group_name", "未知")
                    self.errmsg.append(f"应援团 {name} 签到未确认（{reason(exc)}）")
                else:
                    success += 1
        except Exception as exc:
            self.errmsg.append(f"应援团列表读取中断（{reason(exc)}）")
            if not total:
                return
        self.message.append(
            f"【{self.name}】应援团签到接口成功 {success}/{total}，"
            f"未确认 {total - success}，跳过 {skipped}（不代表亲密度到账）"
        )
