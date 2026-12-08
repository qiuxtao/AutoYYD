import asyncio
import json
from base64 import b64decode, b64encode
from datetime import datetime

import httpx
import pytest
from gmssl.sm4 import SM4_ENCRYPT, CryptSM4
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core import http_client, version
from core.auth import AuthManager
from core.yun import YunCore
from jobs import tasks
from jobs.automatic_schedules import AutomaticStart
from jobs.daily_quota import SHANGHAI_TZ, account_key
from web import models


WAF_405_HTML = (
    '<!doctypehtml><html lang="zh-cn"><meta charset="utf-8"><title>405</title>'
    '<script>var cn_tips={block_message:"很抱歉，由于您访问的URL有可能对网站造成安全威胁，您的访问被阻断。"};</script>'
    '<textarea id="renderData" style="display:none">{"traceid":"2f63a3ef17967318741681940e5903","lang":"cn"}</textarea>'
)


def _sm4_key_b64() -> str:
    return b64encode(b"0123456789abcdef").decode()


def _encrypt_sm4_json(obj: dict, key_b64: str) -> str:
    crypt = CryptSM4()
    crypt.set_key(b64decode(key_b64), SM4_ENCRYPT)
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return b64encode(crypt.crypt_ecb(raw)).decode()


@pytest.fixture(autouse=True)
def reset_http_and_alert_state():
    http_client.clear_http_sessions()
    tasks._CHECK_ALERT_COOLDOWN.clear()
    yield
    http_client.clear_http_sessions()
    tasks._CHECK_ALERT_COOLDOWN.clear()


def test_login_and_yun_core_share_acw_tc_cookie_across_loops_and_align_headers(monkeypatch):
    requests_seen = []
    sm4_key = _sm4_key_b64()

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "header_items": list(request.headers.items()),
            }
        )
        if request.url.path.endswith("/login/appLogin"):
            body = _encrypt_sm4_json({"code": 200, "data": {"token": "tok-123"}}, sm4_key)
            return httpx.Response(
                200,
                text=body,
                headers={"Set-Cookie": "acw_tc=waf-cookie-user1; path=/; HttpOnly; Max-Age=1800"},
            )
        body = _encrypt_sm4_json({"code": 200, "data": []}, sm4_key)
        return httpx.Response(200, text=body)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        http_client,
        "_create_native_client",
        lambda cookies: (
            lambda c: (c.headers.clear(), c.headers.update({"User-Agent": "okhttp/4.9.1", "Accept-Encoding": "gzip"}), c)[2]
        )(httpx.AsyncClient(cookies=cookies, transport=transport)),
    )
    monkeypatch.setattr(YunCore, "encrypt_sm2", lambda self, _k: "enc-key")

    auth = AuthManager("dev-id-1", "Xiaomi", "14", "3.6.8", "md5k", "android", sm4_key, "enc-fixed")
    login_res = asyncio.run(
        auth.login("u1", "pass1", "195", "https://sports.aiyyd.com:8000", "appLogin", "uuid-1", "1700000000")
    )
    assert login_res["token"] == "tok-123"

    # 第二次 asyncio.run 在新的事件循环中运行，仍应携带上一循环中保存的 acw_tc Cookie
    core = YunCore(
        login_res["token"],
        "dev-id-1",
        "Xiaomi",
        "uuid-1",
        "",
        "1700000001",
        "https://sports.aiyyd.com:8000/",
        "195",
        "3.6.8",
        "md5k",
        "android",
        "",
        "",
        sm4_key,
        "enc-fixed",
        {},
        "14",
    )
    ok, _ = asyncio.run(core.get_terms())
    assert not ok  # 空列表触发 "没有任何学期数据"，但已走完真实 HTTP 请求

    # 不同设备/账号使用各自独立会话，不串用 user1 的 Cookie
    auth_other = AuthManager("dev-id-2", "Xiaomi", "14", "3.6.8", "md5k", "android", sm4_key, "enc-fixed")
    asyncio.run(
        auth_other.login("u2", "pass2", "195", "https://sports.aiyyd.com:8000", "appLogin", "uuid-2", "1700000002")
    )

    assert len(requests_seen) == 3
    login_headers = requests_seen[0]["headers"]
    terms_headers = requests_seen[1]["headers"]
    other_headers = requests_seen[2]["headers"]

    # 验证真实请求头与真机 OkHttp 4.9.1 对齐
    for hdr in (login_headers, terms_headers):
        assert hdr["content-type"] == "application/json"
        assert hdr["user-agent"] == "okhttp/4.9.1"
        assert hdr["accept-encoding"] == "gzip"
        assert hdr["deviceid"] == "dev-id-1"
        assert hdr["sysversion"] == "14"
        assert "accept" not in hdr

    assert "cookie" not in login_headers
    assert terms_headers["cookie"] == "acw_tc=waf-cookie-user1"
    assert "cookie" not in other_headers


def test_waf_405_html_formatted_without_raw_html_noise(monkeypatch):
    sm4_key = _sm4_key_b64()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(405, text=WAF_405_HTML)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        http_client,
        "_create_native_client",
        lambda cookies: httpx.AsyncClient(cookies=cookies, transport=transport),
    )
    monkeypatch.setattr(YunCore, "encrypt_sm2", lambda self, _k: "enc-key")

    auth = AuthManager("dev-1", "Xiaomi", "14", "3.6.8", "md5k", "android", sm4_key, "enc-fixed")
    with pytest.raises(Exception) as exc_info:
        asyncio.run(
            auth.login("u1", "secret-pw", "195", "https://sports.aiyyd.com:8000", "appLogin", "uuid-1", "1700000000")
        )
    msg = str(exc_info.value)
    assert "405" in msg
    assert "阿里云 WAF" in msg
    assert "2f63a3ef17967318741681940e5903" in msg
    assert "<!doctypehtml>" not in msg
    assert "secret-pw" not in msg

    core = YunCore(
        "tok", "dev-1", "Xiaomi", "uuid-1", "", "1700000001",
        "https://sports.aiyyd.com:8000", "195", "3.6.8", "md5k", "android",
        "", "", sm4_key, "enc-fixed", {}, "14",
    )
    ok, term_err = asyncio.run(core.get_terms())
    assert not ok
    assert "405" in term_err
    assert "阿里云 WAF" in term_err


@pytest.fixture
def alert_runner(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'alerts.db'}")
    models.Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    now = SHANGHAI_TZ.localize(datetime(2026, 12, 8, 7, 0))
    alerts = []

    monkeypatch.setattr(tasks, "SessionLocal", sessions)
    monkeypatch.setattr(tasks, "business_now", lambda: now)
    monkeypatch.setattr(tasks, "ACTIVE_RUNNING_TASKS", {})
    monkeypatch.setattr(tasks, "_AUTOMATIC_SCHEDULE_STATUSES", {})
    monkeypatch.setattr(
        tasks,
        "_dispatch_notify_failed",
        lambda chat_id, notify_type, username, reason, face_info=None: alerts.append(
            (chat_id, notify_type, username, reason)
        ),
    )

    async def fake_version(**kwargs):
        return "3.6.8"

    monkeypatch.setattr(version, "get_latest_app_version", fake_version)

    with sessions() as db:
        db.add(models.SystemConfig(id=1, yun_app_edition="3.6.8"))
        pg = models.PushGroup(id=1, name="测试群", qq_number="group-openid-1", qq_notify_type="group")
        db.add(pg)
        db.flush()

        u1 = models.User(
            username="学生甲", school_id="195", yun_username="S001",
            daily_run_limit=1, push_group_id=pg.id,
        )
        u2 = models.User(
            username="学生乙", school_id="195", yun_username="S002",
            daily_run_limit=1, push_group_id=pg.id,
        )
        u3 = models.User(
            username="学生丙", school_id="195", yun_username="S003",
            daily_run_limit=1, qq_number="private-openid-3", qq_notify_type="private",
        )
        db.add_all([u1, u2, u3])
        db.flush()

        s1 = models.Schedule(user_id=u1.id, target_time="07:00", is_active=True)
        s2 = models.Schedule(user_id=u2.id, target_time="07:00", is_active=True)
        s3 = models.Schedule(user_id=u3.id, target_time="07:00", is_active=True)
        db.add_all([s1, s2, s3])
        db.flush()
        db.commit()
        ids = {
            "u1": (u1.id, account_key(u1), s1.id),
            "u2": (u2.id, account_key(u2), s2.id),
            "u3": (u3.id, account_key(u3), s3.id),
        }

    yield sessions, now, alerts, ids
    engine.dispose()


def test_evaluate_logs_runlog_and_throttles_shared_group_waf_alerts(alert_runner, monkeypatch):
    sessions, now, alerts, ids = alert_runner

    async def fail_login(*args):
        raise Exception("登录请求被拒绝 (HTTP 405 拦截 (阿里云 WAF 风控阻断, traceid=2f63a3ef17967318741681940e5903))")

    monkeypatch.setattr(tasks, "_login_run_user", fail_login)

    for key in ("u1", "u2", "u3"):
        uid, acct, sid = ids[key]
        asyncio.run(tasks.evaluate_automatic_schedules(uid, AutomaticStart(acct, now)))
        assert tasks.automatic_waiting_status(sid, now.date()) == "pending"

    # 3 个账号全部写入了 RunLog 与调度失败状态
    with sessions() as db:
        logs = db.query(models.RunLog).order_by(models.RunLog.id).all()
        assert len(logs) == 3
        for log in logs:
            assert log.status == "Failed"
            assert "405" in log.message
            assert "阿里云 WAF" in log.message
            sched = db.get(models.Schedule, log.schedule_id)
            assert sched.last_run_status == "Failed"

    # 同群 u1 和 u2 5 分钟内合并只推 1 次群告警；独立私聊 u3 正常推送 1 次
    assert len(alerts) == 2
    assert alerts[0][0] == "group-openid-1"
    assert "合并静默" in alerts[0][3]
    assert alerts[1][0] == "private-openid-3"


def test_evaluate_account_specific_errors_notify_separately_and_history_error_is_logged(alert_runner, monkeypatch):
    sessions, now, alerts, ids = alert_runner

    async def fake_login(*args):
        return "tok-ok"

    async def fake_history(self, day, *, terms=None):
        if self.my_token == "tok-ok":
            return False, "HTTP 502: Bad Gateway"
        return True, []

    monkeypatch.setattr(tasks, "_login_run_user", fake_login)
    monkeypatch.setattr(YunCore, "get_automatic_run_history", fake_history)

    # 先测读取云端记录返回 (False, err) 场景：u1 和 u2 同群收到 1 次网关 5xx 告警
    for key in ("u1", "u2"):
        uid, acct, _ = ids[key]
        asyncio.run(tasks.evaluate_automatic_schedules(uid, AutomaticStart(acct, now)))

    with sessions() as db:
        logs = db.query(models.RunLog).all()
        assert len(logs) == 2
        assert all("HTTP 502: Bad Gateway" in row.message for row in logs)
    assert len(alerts) == 1

    # 再测非共享的账号级错误（如密码错误）：同一群内不同账号应各自告警，不互相屏蔽
    tasks._CHECK_ALERT_COOLDOWN.clear()

    async def fail_password(user, *args):
        raise Exception("Login failed internal error 500: 账号或密码错误")

    monkeypatch.setattr(tasks, "_login_run_user", fail_password)
    for key in ("u1", "u2"):
        uid, acct, _ = ids[key]
        asyncio.run(tasks.evaluate_automatic_schedules(uid, AutomaticStart(acct, now)))

    assert len(alerts) == 3
    assert alerts[1][2] == "学生甲"
    assert alerts[2][2] == "学生乙"


def test_reserve_failure_writes_runlog_and_notifies_while_qualified_skip_does_not(alert_runner, monkeypatch):
    sessions, now, alerts, ids = alert_runner
    uid, acct, sid = ids["u1"]

    class FakeCore:
        def __init__(self, *args):
            self.runFaceStatus = "N"
            self.crsRunRecordId = None
            self.recordStartTime = None

        async def init_run_info(self):
            return True, "ok"

        async def get_automatic_run_history(self, day, *, terms=None):
            return state["history"]

        async def get_current_effective_runs(self):
            return 0

    state = {"history": (False, "HTTP 405 拦截 (阿里云 WAF 风控阻断)")}
    monkeypatch.setattr(tasks, "YunCore", FakeCore)

    async def fake_login(*args):
        return "tok-ok"

    monkeypatch.setattr(tasks, "_login_run_user", fake_login)

    # 1. 二次复核失败：应记录 Failed RunLog 并发送告警
    asyncio.run(tasks.run_job_for_user(uid, sid, automatic=AutomaticStart(acct, now)))
    assert len(alerts) == 1
    assert "405" in alerts[0][3]
    with sessions() as db:
        logs = db.query(models.RunLog).filter(models.RunLog.schedule_id == sid).all()
        assert len(logs) == 1
        assert logs[0].status == "Failed"

    # 2. 今日已在手机端达标（正常跳过）：不应写入 Failed RunLog 也不应发送失败通知
    state["history"] = (True, [{"id": "app-1", "startTime": "2026-12-08 06:30:00", "qualified": 1}])
    asyncio.run(tasks.run_job_for_user(uid, sid, automatic=AutomaticStart(acct, now)))
    assert len(alerts) == 1
    with sessions() as db:
        logs = db.query(models.RunLog).filter(models.RunLog.schedule_id == sid).all()
        assert len(logs) == 1


def test_get_run_detail_reuses_cookie_and_formats_405(monkeypatch):
    sm4_key = _sm4_key_b64()
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.headers))
        if request.url.path.endswith("/login/appLogin"):
            body = _encrypt_sm4_json({"code": 200, "data": {"token": "tok-detail"}}, sm4_key)
            return httpx.Response(200, text=body, headers={"Set-Cookie": "acw_tc=detail-cookie; path=/"})
        return httpx.Response(405, text=WAF_405_HTML)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        http_client,
        "_create_native_client",
        lambda cookies: (
            lambda c: (c.headers.clear(), c.headers.update({"User-Agent": "okhttp/4.9.1", "Accept-Encoding": "gzip"}), c)[2]
        )(httpx.AsyncClient(cookies=cookies, transport=transport)),
    )
    monkeypatch.setattr(YunCore, "encrypt_sm2", lambda self, _k: "enc-key")

    auth = AuthManager("dev-d", "Xiaomi", "14", "3.6.8", "md5k", "android", sm4_key, "enc-fixed")
    res = asyncio.run(auth.login("u", "p", "195", "https://sports.aiyyd.com:8000", "appLogin", "uuid-d", "1700000000"))

    core = YunCore(
        res["token"], "dev-d", "Xiaomi", "uuid-d", "", "1700000001",
        "https://sports.aiyyd.com:8000", "195", "3.6.8", "md5k", "android",
        "", "", sm4_key, "enc-fixed", {}, "14",
    )
    ok, msg = asyncio.run(core.get_run_detail("run-1", "term-1"))
    assert not ok
    assert "405" in msg
    assert "阿里云 WAF" in msg
    assert seen[1]["cookie"] == "acw_tc=detail-cookie"
    assert seen[1]["content-type"] == "application/json"
    assert seen[1]["sysversion"] == "14"
