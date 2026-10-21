# -*- coding: utf-8 -*-
import io
import os
import unittest
from PIL import Image
import numpy as np

from core.face_service import inspect_face_image, QualityMetrics


class TestFaceService(unittest.TestCase):
    def test_corrupt_bytes(self):
        """测试损坏的字节流"""
        res = inspect_face_image(b"not_an_image_data")
        self.assertFalse(res.ok)
        self.assertTrue(any("损坏" in r or "格式" in r for r in res.reasons))

    def test_too_dark_image(self):
        """测试过暗图片（平均亮度 < 45）"""
        img = Image.new("RGB", (400, 500), color=(10, 10, 10))
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        res = inspect_face_image(buf.getvalue())
        self.assertFalse(res.ok)
        self.assertTrue(any("光线过暗" in r for r in res.reasons))

    def test_too_bright_image(self):
        """测试过曝图片（平均亮度 > 225）"""
        img = Image.new("RGB", (400, 500), color=(250, 250, 250))
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        res = inspect_face_image(buf.getvalue())
        self.assertFalse(res.ok)
        self.assertTrue(any("光线过曝" in r for r in res.reasons))

    def test_low_contrast_image(self):
        """测试对比度不足图片"""
        img = Image.new("RGB", (400, 500), color=(128, 128, 128))
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        res = inspect_face_image(buf.getvalue())
        self.assertFalse(res.ok)
        self.assertTrue(any("对比度不足" in r for r in res.reasons))

    def test_stretched_aspect_ratio(self):
        """测试长宽比严重失真（如 1000x200 扁长图）"""
        arr = np.random.randint(50, 200, (200, 1000, 3), dtype=np.uint8)
        img = Image.fromarray(arr)
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        res = inspect_face_image(buf.getvalue())
        self.assertFalse(res.ok)
        self.assertTrue(any("拉伸" in r for r in res.reasons))

    def test_no_face_detected(self):
        """测试随机噪点背景图（无人脸）"""
        np.random.seed(42)
        arr = np.random.randint(60, 180, (500, 400, 3), dtype=np.uint8)
        img = Image.fromarray(arr)
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        res = inspect_face_image(buf.getvalue())
        self.assertFalse(res.ok)
        self.assertTrue(any("未检测到清晰正面人脸" in r for r in res.reasons))

    def test_official_k_gate_framing_limits(self):
        """测试 100% 官方 APK 质量门取景约束：距离过远/过近及边界违背"""
        import yun_face as yf

        # 1. 占宽 < 40% 报过远
        box_far = (400.0, 500.0, 600.0, 740.0)
        pts_far = [(450.0, 570.0), (550.0, 570.0), (500.0, 630.0), (460.0, 690.0), (540.0, 690.0)]
        g_far = yf.check_framing(box_far, pts_far, 1000, 1400)
        self.assertFalse(g_far.ok)
        self.assertIn("距离摄像头过远", g_far.reason)

        # 2. 占宽 > 65% 报过近
        box_near = (100.0, 300.0, 800.0, 1100.0)
        pts_near = [(300.0, 500.0), (600.0, 500.0), (450.0, 700.0), (350.0, 850.0), (550.0, 850.0)]
        g_near = yf.check_framing(box_near, pts_near, 1000, 1400)
        self.assertFalse(g_near.ok)
        self.assertIn("距离摄像头过近", g_near.reason)

        # 3. 边界越界 (下巴 > 80% 高度) 报请将正脸调整到识别框内
        box_bottom = (300.0, 300.0, 700.0, 900.0)  # y2=900/1000 = 90% > 80%
        pts_bottom = [(400.0, 450.0), (600.0, 450.0), (500.0, 600.0), (420.0, 750.0), (580.0, 750.0)]
        g_bottom = yf.check_framing(box_bottom, pts_bottom, 1000, 1000)
        self.assertFalse(g_bottom.ok)
        self.assertIn("请将正脸调整到识别框内", g_bottom.reason)

    def test_real_photos_inspection(self):
        """测试用户上传照片在包含纯真预处理与双重官方复检下的真实表现"""
        user_uploads_dir = r"C:/Users/qiuxtao/.gemini/antigravity/brain/b4e61d12-ee93-41dd-8a41-b0ec1b9eba84/.user_uploaded"
        p_far = os.path.join(user_uploads_dir, "media_1789905809102.jpg")

        # 戴耳机生活照原图人脸占宽 38.35% < 40% (原本报错过远)，经纯真原生预处理后官方二次复检通过
        if os.path.exists(p_far):
            with open(p_far, "rb") as f:
                raw = f.read()
            res = inspect_face_image(raw)
            self.assertTrue(res.ok)
            self.assertTrue(res.preprocessed)
            self.assertIsNotNone(res.original_error)
            self.assertIn("距离摄像头过远", res.original_error)
            self.assertTrue(any("原图未达标" in r for r in res.reasons))
            self.assertTrue(any("官方取景质量门二次复检通过" in r for r in res.reasons))


if __name__ == "__main__":
    unittest.main()

