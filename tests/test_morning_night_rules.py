import datetime
import io
import os
import sqlite3

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from core import face_service
from core.yun import MORNING_TARGET_RUNS, NIGHT_TARGET_RUNS, TOTAL_TARGET_RUNS, YunCore
from jobs import tasks as task_jobs
from web import database as web_db
from web import models
from web.dependencies import check_admin
from web.routers import faces as faces_router
from web.routers import schedules as schedules_router
from web.routers import yun_history as history_router


def _build_synthetic_face_jpeg(
    width: int = 300,
    height: int = 400,
    bg_val: int = 18,
    bg_texture_amp: int = 4,
    face_val: int = 120,
    texture_amp: int = 40,
) -> bytes:
    """生成用于质检测试的合成自拍 JPEG（中心区域为亮度/对比度可控的人脸区域）。"""
    arr = np.full((height, width, 3), bg_val, dtype=np.int16)
    yy, xx = np.mgrid[0:height, 0:width]
    bg_noise = (((xx // 12 + yy // 12) % 2) * 2 - 1) * bg_texture_amp
    arr = np.clip(arr + bg_noise[..., None], 0, 255)

    # 中心人脸框 [75:225, 100:290] 内构造明显五官与明暗纹理，保证局部亮度与标准差充足
    fx1, fy1, fx2, fy2 = 75, 100, 225, 290
    sub_y, sub_x = np.mgrid[fy1:fy2, fx1:fx2]
    pattern = (((sub_x // 8 + sub_y // 8) % 2) * 2 - 1) * texture_amp
    arr[fy1:fy2, fx1:fx2, :] = np.clip(face_val + pattern[..., None], 0, 255)

    img = Image.fromarray(arr.astype(np.uint8))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def test_resolve_schedule_period():
    # 自动推导模式：晨跑 06:30—07:50，夜跑 19:00—20:30，其余不限
    assert YunCore.resolve_schedule_period("06:30", "auto") == "morning"
    assert YunCore.resolve_schedule_period("07:05", "auto") == "morning"
    assert YunCore.resolve_schedule_period("07:50", "auto") == "morning"
    assert YunCore.resolve_schedule_period("19:00", "auto") == "night"
    assert YunCore.resolve_schedule_period("19:45", "auto") == "night"
    assert YunCore.resolve_schedule_period("20:30", "auto") == "night"

    assert YunCore.resolve_schedule_period("06:29", "auto") == "any"
    assert YunCore.resolve_schedule_period("07:51", "auto") == "any"
    assert YunCore.resolve_schedule_period("15:00", "auto") == "any"
    assert YunCore.resolve_schedule_period("18:59", "auto") == "any"
    assert YunCore.resolve_schedule_period("20:31", "auto") == "any"

    # 显式指定时段优先于定时字段
    assert YunCore.resolve_schedule_period("08:00", "morning") == "morning"
    assert YunCore.resolve_schedule_period("08:00", "MORNING") == "morning"
    assert YunCore.resolve_schedule_period("21:00", "night") == "night"
    assert YunCore.resolve_schedule_period("06:45", "any") == "any"


def test_classify_run_record_and_summarize_term_runs():
    assert MORNING_TARGET_RUNS == 30
    assert NIGHT_TARGET_RUNS == 30
    assert TOTAL_TARGET_RUNS == 60

    assert YunCore.classify_run_record_period({"recordEndTime": "2026-10-12 06:48:11"}) == "morning"
    assert YunCore.classify_run_record_period({"endTime": "2026-10-12 07:45:00"}) == "morning"
    assert YunCore.classify_run_record_period({"recordEndTime": "2026-10-12 19:22:09"}) == "night"
    assert YunCore.classify_run_record_period({"recordDate": "2026-10-12 20:15:30"}) == "night"
    assert YunCore.classify_run_record_period({"recordEndTime": "2026-10-12 14:10:00"}) == "other"

    records = []
    # 35 次晨跑合格（超出 30 次的部分不计入 60 次有效累加）
    for i in range(35):
        records.append({"recordEndTime": f"2026-10-{(i % 28) + 1:02d} 07:10:00", "qualified": 1})
    # 12 次夜跑合格
    for i in range(12):
        records.append({"recordEndTime": f"2026-10-{(i % 28) + 1:02d} 19:35:00", "isQualified": True})
    # 2 次午后合格 + 3 次不合格（不计入合格统计）
    for _ in range(2):
        records.append({"recordEndTime": "2026-10-03 14:00:00", "qualifiedStatus": "合格"})
    for _ in range(3):
        records.append({"recordEndTime": "2026-10-04 07:20:00", "qualified": 0})

    summary = YunCore.summarize_term_runs(records)
    assert summary["total_runs"] == 52
    assert summary["raw_qualified_runs"] == 49
    assert summary["morning_qualified"] == 35
    assert summary["night_qualified"] == 12
    assert summary["other_qualified"] == 2
    assert summary["effective_qualified"] == 30 + 12 + 2

    # 晨跑 30 + 夜跑 30 时恰好累计 60 次
    full_records = (
        [{"recordEndTime": "2026-11-01 07:00:00", "qualified": 1}] * 30
        + [{"recordEndTime": "2026-11-01 19:30:00", "qualified": 1}] * 30
    )
    full_summary = YunCore.summarize_term_runs(full_records)
    assert full_summary["effective_qualified"] == 60


def test_select_cralist_entry():
    cralist = [
        {"raId": 101, "raName": "日常自由跑", "raRunTime": "全天"},
        {"raId": 102, "raName": "校园晨跑", "raRunTime": "06:30-07:50"},
        {"raId": 103, "raName": "校园夜跑", "raRunTime": "19:00-20:30"},
    ]

    morning_sel = YunCore._select_cralist_entry(cralist, "morning")
    night_sel = YunCore._select_cralist_entry(cralist, "night")
    any_sel = YunCore._select_cralist_entry(cralist, "any")

    assert morning_sel["raId"] == 102
    assert night_sel["raId"] == 103
    assert any_sel["raId"] == 101

    # 无精确时段规则时回退到首条可用规则，不崩溃
    plain_list = [{"raId": 201, "raName": "阳光体育"}]
    assert YunCore._select_cralist_entry(plain_list, "night")["raId"] == 201

    with pytest.raises(ValueError, match="cralist is empty"):
        YunCore._select_cralist_entry([], "morning")


def test_clamp_delay_for_period():
    # 晨跑 06:40 触发，申请随机延迟 30 分钟（需预留 16 分钟完赛，最晚 07:34 起跑 -> 可延迟 54 分钟 >= 30）
    dt_m_early = datetime.datetime(2026, 11, 14, 6, 40, 0)
    assert task_jobs.clamp_delay_for_period(dt_m_early, "morning", 30, est_run_minutes=16) == 30 * 60

    # 晨跑 07:25 触发，最晚安全起跑为 07:34 -> 仅允许延迟 9 分钟 (540s)
    dt_m_late = datetime.datetime(2026, 11, 14, 7, 25, 0)
    assert task_jobs.clamp_delay_for_period(dt_m_late, "morning", 30, est_run_minutes=16) == 9 * 60

    # 晨跑 07:40 已超过最晚安全起跑时间 -> 不再延迟 (0s)
    dt_m_over = datetime.datetime(2026, 11, 14, 7, 40, 0)
    assert task_jobs.clamp_delay_for_period(dt_m_over, "morning", 30, est_run_minutes=16) == 0

    # 夜跑 20:10 触发，最晚安全起跑为 20:14 -> 裁剪为 4 分钟 (240s)
    dt_n_late = datetime.datetime(2026, 11, 14, 20, 10, 0)
    assert task_jobs.clamp_delay_for_period(dt_n_late, "night", 25, est_run_minutes=16) == 4 * 60

    # 不限时段不裁剪
    assert task_jobs.clamp_delay_for_period(dt_m_late, "any", 25, est_run_minutes=16) == 25 * 60


def test_inspect_face_image_night_portrait_and_scene_suggestion(monkeypatch):
    fake_box = (75.0, 100.0, 225.0, 290.0)
    fake_points = [
        (120.0, 170.0),
        (180.0, 170.0),
        (150.0, 205.0),
        (130.0, 240.0),
        (170.0, 240.0),
    ]
    monkeypatch.setattr(
        face_service,
        "detect_face_yunet",
        lambda _img: (fake_box, fake_points, 0.99),
    )

    # 1. 夜间暗背景自拍：整体平均亮度 < 45，但中心人脸框清晰明亮，应通过且建议归类 night
    night_bytes = _build_synthetic_face_jpeg(bg_val=16, bg_texture_amp=4, face_val=120, texture_amp=40)
    night_res = face_service.inspect_face_image(night_bytes, auto_rotate=False)
    assert night_res.ok is True, night_res.reasons
    assert night_res.metrics.brightness < 45.0
    assert night_res.metrics.face_brightness >= 45.0
    assert night_res.metrics.suggested_scene == "night"

    # 2. 整张过暗废片（人脸本身也过暗）：应被拒绝
    too_dark_bytes = _build_synthetic_face_jpeg(bg_val=10, bg_texture_amp=2, face_val=16, texture_amp=4)
    too_dark_res = face_service.inspect_face_image(too_dark_bytes, auto_rotate=False)
    assert too_dark_res.ok is False

    # 3. 偏暗室内/傍晚图片（全局亮度 < 95）：建议归类 night
    dim_bytes = _build_synthetic_face_jpeg(bg_val=76, bg_texture_amp=28, face_val=92, texture_amp=36)
    dim_res = face_service.inspect_face_image(dim_bytes, auto_rotate=False)
    assert dim_res.ok is True, dim_res.reasons
    assert dim_res.metrics.brightness < 95.0
    assert dim_res.metrics.suggested_scene == "night"

    # 4. 明亮白天图片（全局亮度 >= 95）：建议归类 morning
    bright_bytes = _build_synthetic_face_jpeg(bg_val=135, bg_texture_amp=30, face_val=145, texture_amp=38)
    bright_res = face_service.inspect_face_image(bright_bytes, auto_rotate=False)
    assert bright_res.ok is True, bright_res.reasons
    assert bright_res.metrics.brightness >= 95.0
    assert bright_res.metrics.suggested_scene == "morning"


def test_select_face_for_scene_isolation_and_lru():
    now = datetime.datetime.now()
    candidates = [
        {"id": 1, "scene_type": "morning", "use_count": 0, "last_used_at": None},
        {"id": 2, "scene_type": "night", "use_count": 0, "last_used_at": None},
        {"id": 3, "scene_type": "both", "use_count": 0, "last_used_at": None},
    ]
    assert task_jobs.select_face_for_scene(candidates, "morning")["id"] == 1
    assert task_jobs.select_face_for_scene(candidates, "night")["id"] == 2
    assert task_jobs.select_face_for_scene(candidates[1:], "morning") is None
    assert task_jobs.select_face_for_scene(candidates[:1], "night") is None

    lru_pool = [
        {"id": 10, "scene_type": "night", "use_count": 5, "last_used_at": now},
        {"id": 11, "scene_type": "night", "use_count": 0, "last_used_at": None},
        {"id": 12, "scene_type": "night", "use_count": 0, "last_used_at": None},
        {"id": 13, "scene_type": "night", "use_count": 0, "last_used_at": None},
    ]
    chosen_ids = {task_jobs.select_face_for_scene(lru_pool, "night")["id"] for _ in range(25)}
    assert chosen_ids.issubset({11, 12, 13})


@pytest.mark.parametrize(("started", "scene"), [
    ("2026-11-14 05:59:59", "night"),
    ("2026-11-14 06:00:00", "morning"),
    ("2026-11-14 12:00:00", "morning"),
    ("2026-11-14T09:59:59+00:00", "morning"),
    ("2026-11-14T10:00:00Z", "night"),
    (None, "night"),
])
def test_photo_scene_uses_beijing_start_time(started, scene):
    requested = datetime.datetime(2026, 11, 14, 19, 0)
    assert task_jobs.start_photo_scene(started, requested) == scene


def test_schema_migration_and_independent_period_deactivation(tmp_path, monkeypatch):
    db_path = tmp_path / "test_migration.db"
    # 1. 手工创建旧版 schema（缺少新字段）验证自动平滑迁移
    raw_conn = sqlite3.connect(db_path)
    raw_conn.executescript(
        """
        CREATE TABLE system_configs (
            id INTEGER PRIMARY KEY
        );
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            username VARCHAR NOT NULL,
            password_hash VARCHAR,
            yun_username VARCHAR,
            yun_password VARCHAR,
            current_qualified_runs INTEGER DEFAULT 0
        );
        CREATE TABLE user_faces (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL,
            file_path VARCHAR NOT NULL,
            filename VARCHAR NOT NULL,
            brightness FLOAT DEFAULT 0.0,
            check_detail TEXT DEFAULT ''
        );
        INSERT INTO user_faces (id, user_id, file_path, filename, brightness, check_detail)
        VALUES
            (1, 1, 'faces/1/old_night.jpg', 'old_night.jpg', 68.3, '{"brightness": 68.3}'),
            (2, 1, 'faces/1/old_morning.jpg', 'old_morning.jpg', 151.8, '{"brightness": 151.8}');
        CREATE TABLE schedules (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL,
            target_time VARCHAR NOT NULL,
            target_run_count INTEGER DEFAULT 0,
            is_active BOOLEAN DEFAULT 1,
            last_run_status VARCHAR DEFAULT 'Pending'
        );
        CREATE TABLE run_logs (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL,
            status VARCHAR,
            message TEXT
        );
        """
    )
    raw_conn.commit()
    raw_conn.close()

    test_engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    monkeypatch.setattr(web_db, "engine", test_engine)
    monkeypatch.setattr(task_jobs, "SessionLocal", TestingSessionLocal)

    web_db.ensure_schema_compatibility()
    models.Base.metadata.create_all(bind=test_engine)
    # 再次调用验证幂等性
    web_db.ensure_schema_compatibility()

    with test_engine.connect() as conn:
        user_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(users)")).fetchall()}
        face_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(user_faces)")).fetchall()}
        sched_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(schedules)")).fetchall()}

    assert {"current_morning_runs", "current_night_runs"}.issubset(user_cols)
    assert {"scene_type", "use_count", "last_used_at"}.issubset(face_cols)
    assert "run_period" in sched_cols

    # 验证存量照片已按当时保存的 brightness 自动归类（<95 归 night，>=95 归 morning）
    with test_engine.connect() as conn:
        migrated_scenes = dict(
            conn.execute(text("SELECT id, scene_type FROM user_faces ORDER BY id")).fetchall()
        )
    assert migrated_scenes == {1: "night", 2: "morning"}

    # 存量通用标签按光线分类，保留明确的白天或夜间标签。
    with test_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO user_faces (id, user_id, file_path, filename, brightness, scene_type, check_detail) "
                "VALUES (3, 1, 'faces/1/manual_both.jpg', 'manual_both.jpg', 100.0, 'both', '{\"scene_manual\": true, \"face_brightness\": 130.0}')"
            )
        )
        # 模拟曾执行过旧版首次迁移（scene_type='both' 但 check_detail 无 suggested_scene / scene_manual）
        conn.execute(
            text(
                "INSERT INTO user_faces (id, user_id, file_path, filename, brightness, scene_type, check_detail) "
                "VALUES (4, 1, 'faces/1/legacy_both.jpg', 'legacy_both.jpg', 72.0, 'both', '{\"brightness\": 72.0}')"
            )
        )
        conn.execute(text("UPDATE user_faces SET brightness = 155.0 WHERE id = 1"))
    web_db.ensure_schema_compatibility()
    with test_engine.connect() as conn:
        scenes_after = dict(
            conn.execute(text("SELECT id, scene_type FROM user_faces ORDER BY id")).fetchall()
        )
    assert scenes_after == {1: "night", 2: "morning", 3: "night", 4: "night"}

    # 2. 使用完整建表的独立测试库验证：同一用户晨跑/夜跑两套计划各自满 30 次独立停用
    deact_db_path = tmp_path / "test_deactivation.db"
    deact_engine = create_engine(
        f"sqlite:///{deact_db_path}", connect_args={"check_same_thread": False}
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=deact_engine)
    models.Base.metadata.create_all(bind=deact_engine)
    monkeypatch.setattr(task_jobs, "SessionLocal", TestingSessionLocal)

    db = TestingSessionLocal()
    user = models.User(
        username="20260001",
        password_hash="h",
        yun_username="20260001",
        yun_password="pwd",
        school_id="100",
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    morning_sched = models.Schedule(
        user_id=user.id,
        group_id="grp-m",
        group_name="晨跑组",
        target_time="06:45",
        route_type="R1",
        run_period="morning",
        target_run_count=30,
        is_active=True,
    )
    night_sched = models.Schedule(
        user_id=user.id,
        group_id="grp-n",
        group_name="夜跑组",
        target_time="19:15",
        route_type="R2",
        run_period="night",
        target_run_count=30,
        is_active=True,
    )
    db.add_all([morning_sched, night_sched])
    db.commit()
    db.refresh(morning_sched)
    db.refresh(night_sched)
    m_id, n_id, u_id = morning_sched.id, night_sched.id, user.id
    db.close()

    # 晨跑达成 30 次、夜跑仅 10 次（尽管总计 40 次 >= 30，只停用晨跑，绝不误停夜跑）
    task_jobs.add_log(
        u_id,
        "Success",
        "晨跑完成",
        sched_id=m_id,
        current_qualified_runs=40,
        effective_period="morning",
        morning_qualified_runs=30,
        night_qualified_runs=10,
    )
    # 夜跑当前 10 次汇报（未满 30）
    task_jobs.add_log(
        u_id,
        "Success",
        "夜跑完成",
        sched_id=n_id,
        current_qualified_runs=40,
        effective_period="night",
        morning_qualified_runs=30,
        night_qualified_runs=10,
    )

    db = TestingSessionLocal()
    m_after = db.query(models.Schedule).filter_by(id=m_id).first()
    n_after = db.query(models.Schedule).filter_by(id=n_id).first()
    assert m_after.is_active is False
    assert m_after.last_run_status == "已达标"
    assert n_after.is_active is True
    assert n_after.last_run_status == "Success"
    db.close()

    # 夜跑也达成 30 次后自动停用
    task_jobs.add_log(
        u_id,
        "Success",
        "夜跑达标",
        sched_id=n_id,
        current_qualified_runs=60,
        effective_period="night",
        morning_qualified_runs=30,
        night_qualified_runs=30,
    )
    db = TestingSessionLocal()
    n_done = db.query(models.Schedule).filter_by(id=n_id).first()
    assert n_done.is_active is False
    assert n_done.last_run_status == "已达标"
    db.close()


def test_web_api_faces_scene_and_schedules_period(tmp_path, monkeypatch):
    db_path = tmp_path / "test_api.db"
    test_engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    models.Base.metadata.create_all(bind=test_engine)

    # 创建隔离物理人脸占位文件
    faces_dir = tmp_path / "faces"
    faces_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("m1.jpg", "n1.jpg", "b1.jpg"):
        (faces_dir / fname).write_bytes(b"fake-jpeg")

    monkeypatch.setattr(
        faces_router,
        "get_face_abs_path",
        lambda fp: str(faces_dir / os.path.basename(fp)),
    )

    test_app = FastAPI()
    test_app.include_router(faces_router.router)
    test_app.include_router(schedules_router.router)
    test_app.include_router(history_router.router)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    test_app.dependency_overrides[web_db.get_db] = override_get_db
    test_app.dependency_overrides[check_admin] = lambda: True

    db = TestingSessionLocal()
    user = models.User(
        username="20260002",
        password_hash="h",
        yun_username="20260002",
        yun_password="pwd",
        school_id="101",
        current_qualified_runs=18,
        current_morning_runs=10,
        current_night_runs=8,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    f_m = models.UserFace(
        user_id=user.id,
        file_path="faces/2/m1.jpg",
        filename="m1.jpg",
        is_qualified=True,
        scene_type="morning",
    )
    f_n = models.UserFace(
        user_id=user.id,
        file_path="faces/2/n1.jpg",
        filename="n1.jpg",
        is_qualified=True,
        scene_type="night",
    )
    f_b = models.UserFace(
        user_id=user.id,
        file_path="faces/2/b1.jpg",
        filename="b1.jpg",
        is_qualified=True,
        scene_type="both",
        brightness=100.0,
        check_detail='{"face_brightness": 130.0}',
    )
    db.add_all([f_m, f_n, f_b])
    db.commit()
    db.refresh(f_m)
    uid, fm_id = user.id, f_m.id
    db.close()

    client = TestClient(test_app)

    # 1. GET 白天和夜间照片数，旧通用标签只归入一个分类。
    res_faces = client.get(f"/api/users/{uid}/faces")
    assert res_faces.status_code == 200
    body = res_faces.json()
    assert body["success"] is True
    assert body["morning_count"] == 1
    assert body["night_count"] == 2
    assert body["morning_only_count"] == 1
    assert body["night_only_count"] == 2
    assert "both_count" not in body
    assert next(face for face in body["faces"] if face["filename"] == "b1.jpg")["scene_type"] == "night"

    # 2. PATCH 切换人脸时段
    res_patch = client.patch(f"/api/users/{uid}/faces/{fm_id}/scene", json={"scene_type": "night"})
    assert res_patch.status_code == 200
    assert res_patch.json()["scene_type"] == "night"

    res_faces_after = client.get(f"/api/users/{uid}/faces").json()
    assert res_faces_after["morning_count"] == 0
    assert res_faces_after["night_count"] == 3

    # 非法场景类型校验
    for scene in ("invalid", "both"):
        res_bad = client.patch(f"/api/users/{uid}/faces/{fm_id}/scene", json={"scene_type": scene})
        assert res_bad.status_code == 400

    # 3. POST /schedules/add 创建任务组并在 GET /api/schedules 正确返回 run_period 与晨/夜跑缓存计数
    res_add = client.post(
        "/schedules/add",
        data={
            "group_name": "测试夜跑",
            "target_time": "19:20",
            "route_type": "默认路线",
            "random_delay_minutes": "10",
            "target_run_count": "30",
            "run_period": "night",
            "user_ids": [str(uid)],
        },
        follow_redirects=False,
    )
    assert res_add.status_code == 303

    res_scheds = client.get("/api/schedules")
    assert res_scheds.status_code == 200
    scheds = res_scheds.json()["data"]
    assert len(scheds) == 1
    assert scheds[0]["run_period"] == "night"
    assert scheds[0]["raw_run_period"] == "night"
    assert scheds[0]["current_morning_runs"] == 10
    assert scheds[0]["current_night_runs"] == 8

    # 4. 校验 Jinja2 账号列表模板渲染人脸分池数量正确（确保使用的是 is_qualified 而非错误属性）
    from fastapi.templating import Jinja2Templates
    templates = Jinja2Templates(directory=os.path.join(os.path.dirname(os.path.dirname(__file__)), "web", "templates"))
    db = TestingSessionLocal()
    monkeypatch.setattr(web_db, "engine", test_engine)
    web_db.ensure_schema_compatibility()
    u_loaded = db.query(models.User).filter_by(id=uid).first()
    rendered = templates.get_template("dashboard/panes/accounts.html").render(
        {"request": {}, "users": [u_loaded]}
    )
    assert "白天 0 张 · 夜间 3 张" in rendered
    db.close()
