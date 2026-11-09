# -*- coding: utf-8 -*-
import io
import os
import unittest
import hashlib
from unittest.mock import MagicMock
from PIL import Image

from web import models
from web.database import Base, SessionLocal, engine, ensure_schema_compatibility


class TestFaceDedup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.create_all(bind=engine)
        ensure_schema_compatibility()

    def setUp(self):
        self.db = SessionLocal()
        # 创建临时测试用户
        self.test_user = models.User(
            username="test_dedup_user",
            yun_username="test_dedup_yun",
            yun_password="test_password"
        )
        self.db.add(self.test_user)
        self.db.commit()
        self.db.refresh(self.test_user)

    def tearDown(self):
        # 清理测试数据
        if self.test_user:
            self.db.query(models.UserFace).filter(models.UserFace.user_id == self.test_user.id).delete()
            self.db.query(models.User).filter(models.User.id == self.test_user.id).delete()
            self.db.commit()
        self.db.close()

    def test_user_face_model_has_file_hash(self):
        """测试 UserFace 模型和数据库表包含 file_hash 字段"""
        face = models.UserFace(
            user_id=self.test_user.id,
            file_path="faces/test/fake.jpg",
            filename="fake.jpg",
            file_hash="abc123sha256hash"
        )
        self.db.add(face)
        self.db.commit()
        self.db.refresh(face)
        self.assertEqual(face.file_hash, "abc123sha256hash")

    def test_sha256_deduplication_logic(self):
        """测试上传时的 SHA-256 去重逻辑与跨用户隔离"""
        # 生成两个不同内容的虚拟图片二进制
        img1 = Image.new("RGB", (300, 400), color=(100, 150, 200))
        buf1 = io.BytesIO()
        img1.save(buf1, format="JPEG")
        raw1 = buf1.getvalue()
        hash1 = hashlib.sha256(raw1).hexdigest()

        img2 = Image.new("RGB", (300, 400), color=(120, 160, 210))
        buf2 = io.BytesIO()
        img2.save(buf2, format="JPEG")
        raw2 = buf2.getvalue()
        hash2 = hashlib.sha256(raw2).hexdigest()

        self.assertNotEqual(hash1, hash2)

        # 1. 插入第一张照片入库
        face1 = models.UserFace(
            user_id=self.test_user.id,
            file_path=f"faces/{self.test_user.id}/face1.jpg",
            filename="face1.jpg",
            file_hash=hash1,
            is_qualified=True
        )
        self.db.add(face1)
        self.db.commit()

        # 2. 模拟再次上传相同内容的图片（即使换成不同的文件名 face1_renamed.jpg）
        dup_query = self.db.query(models.UserFace).filter(
            models.UserFace.user_id == self.test_user.id,
            models.UserFace.file_hash == hash1
        ).first()

        self.assertIsNotNone(dup_query)
        self.assertEqual(dup_query.id, face1.id)

        # 3. 模拟上传不同的图片
        new_query = self.db.query(models.UserFace).filter(
            models.UserFace.user_id == self.test_user.id,
            models.UserFace.file_hash == hash2
        ).first()
        self.assertIsNone(new_query)

        # 4. 模拟跨用户隔离测试：另一个用户上传相同内容的照片不应被拦截为自己的重复
        another_user_query = self.db.query(models.UserFace).filter(
            models.UserFace.user_id == 999999,
            models.UserFace.file_hash == hash1
        ).first()
        self.assertIsNone(another_user_query)


if __name__ == "__main__":
    unittest.main()
