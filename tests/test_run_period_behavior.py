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
from core.task_periods import TaskPeriod, effective_minute_counts
from core.yun import YunCore
from jobs import tasks as task_jobs
from web import database as web_db
from web import models
from web.dependencies import check_admin
from web.routers import faces as faces_router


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


def test_term_summary_counts_confirmed_runs_without_time_based_caps():
    completed = [
        {"recordStartTime": "2026-11-04 06:42:00", "qualified": 1, "effectiveNum": 1} for _ in range(33)
    ] + [
        {"recordStartTime": "2026-11-04 12:30:00", "isQualified": True, "effectiveNum": " 2 "},
        {"recordStartTime": "2026-11-04 21:10:00", "qualifiedStatus": "1", "effectiveNum": None},
        {"qualified": 1, "effectiveNum": None},
    ]
    records = completed + [{"qualified": 0, "effectiveNum": 0}, {"qualifiedStatus": "不合格"}]

    assert YunCore.summarize_term_runs(records) == {
        "total_runs": len(records),
        "raw_qualified_runs": len(completed),
        "effective_runs": 35,
    }
    assert YunCore.summarize_term_runs([]) == {"total_runs": 0, "raw_qualified_runs": 0, "effective_runs": 0}
    assert YunCore.summarize_term_runs(records + [{"qualified": True}])["effective_runs"] is None


def test_effective_window_counts_deduplicate_credits_and_use_beijing_times():
    credited = {"id": 1, "startTime": "2026-11-16T11:15:00Z", "effectiveNum": 2}
    records = [
        credited, credited.copy(),
        {"id": 2, "endTime": "2026-11-16 07:45:42", "effectiveNum": 1},
        {"id": 3, "isQualified": 1, "endTime": "2026-11-16 20:12:25", "effectiveNum": None},
        {"id": 4, "isQualified": 1, "endTime": "2026-11-16 20:26:33", "effectiveNum": None},
    ]
    assert effective_minute_counts(records) == {"19:15": 2, "07:45": 1}
    assert YunCore.summarize_term_runs(records)["effective_runs"] == 3
    assert effective_minute_counts([*records, {"effectiveNum": 1}]) is None
    assert effective_minute_counts([*records, {**credited, "effectiveNum": 1}]) is None


def test_missing_effective_values_require_an_exact_match_to_the_official_total():
    credited = {"id": 1, "endTime": "2026-11-16 07:45:42", "isQualified": 1, "effectiveNum": 1}
    omitted = [
        {"id": 2, "isQualified": 1, "endTime": "2026-11-16 20:12:25"},
        {"id": 3, "isQualified": 1, "endTime": "2026-11-16 20:26:33"},
    ]
    records = [credited, *omitted]
    assert effective_minute_counts(records) is None
    assert effective_minute_counts(records, official_total=2) is None
    assert effective_minute_counts(records, official_total=1) == {"07:45": 1}
    assert YunCore.effective_term_records(records, official_total=1) == [(credited, 1), (omitted[0], 0), (omitted[1], 0)]
    assert effective_minute_counts([*records, {**credited, "effectiveNum": "invalid"}], official_total=1) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("response", "expected"), [
    ('{"code":200,"data":{"qualifiedCount":38,"morningQualifiedCount":7}}', 38),
    ('{"code":200,"data":{"qualifiedCount":"0"}}', 0),
    ('{"code":200,"data":{"qualifiedCount":true}}', None),
    ('{"code":200,"data":{"morningQualifiedCount":7}}', None),
    ('{"code":500,"data":{"qualifiedCount":38}}', None),
    ('not json', None),
])
async def test_official_effective_total_reads_home_count_only(monkeypatch, response, expected):
    async def get_home(path, body, *, require_http_success):
        assert (path, body, require_http_success) == ("/run/getHomeRunInfo", "", True)
        return response

    core = YunCore.__new__(YunCore)
    monkeypatch.setattr(core, "default_post", get_home)
    assert await core.get_current_effective_runs() == expected


@pytest.mark.parametrize(("clock", "window", "requested", "allowed"), [
    ("09:40", ("09:30", "10:50"), 30, 30),
    ("10:25", ("09:30", "10:50"), 30, 9),
    ("10:40", ("09:30", "10:50"), 30, 0),
    ("23:52", ("23:00", "00:12"), 25, 4),
    ("10:25", ("00:00", "23:59"), 25, 25),
    ("10:25", None, 25, 25),
])
def test_clamp_delay_for_custom_window(clock, window, requested, allowed):
    now = datetime.datetime.fromisoformat(f"2026-11-24T{clock}:00")
    period = TaskPeriod("Activity", *window, clock, 0) if window else None
    assert task_jobs.clamp_delay_for_period(now, requested, est_run_minutes=16, custom_period=period) == allowed * 60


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


def test_photo_scene_schema_migration(tmp_path, monkeypatch):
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
        INSERT INTO schedules (id, user_id, target_time) VALUES (1, 1, '06:45');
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
    monkeypatch.setattr(web_db, "engine", test_engine)

    web_db.ensure_schema_compatibility()
    models.Base.metadata.create_all(bind=test_engine)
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


def test_web_api_faces_scene(tmp_path, monkeypatch):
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

    # 3. 校验 Jinja2 账号列表模板渲染人脸分池数量正确（确保使用的是 is_qualified 而非错误属性）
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
