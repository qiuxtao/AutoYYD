# -*- coding: utf-8 -*-
import unittest
from unittest.mock import patch, MagicMock

from notifications import qq_bot


class TestQQBot(unittest.TestCase):
    def setUp(self):
        # 每次测试前清空 Token 缓存
        qq_bot._TOKEN_CACHE["access_token"] = ""
        qq_bot._TOKEN_CACHE["expires_at"] = 0

    def test_get_qq_bot_config(self):
        """测试能够从数据库读取QQ开放平台机器人 AppID 和 AppSecret"""
        app_id, secret = qq_bot.get_qq_bot_config()
        self.assertEqual(app_id, "1906362165")
        self.assertTrue(bool(secret))

    @patch("requests.post")
    def test_get_access_token_success(self, mock_post):
        """测试 Access Token 成功获取与缓存"""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "access_token": "mock_test_token_12345",
            "expires_in": 7200
        }
        mock_post.return_value = mock_resp

        token, err = qq_bot.get_access_token(force_refresh=True)

        self.assertIsNone(err)
        self.assertEqual(token, "mock_test_token_12345")
        self.assertEqual(qq_bot._TOKEN_CACHE["access_token"], "mock_test_token_12345")

    @patch("notifications.qq_bot.get_access_token")
    @patch("requests.post")
    def test_send_group_msg_error_formatting(self, mock_post, mock_get_token):
        """测试 40034105 等QQ开放平台业务错误码格式化"""
        mock_get_token.return_value = ("mock_token", None)

        mock_msg_resp = MagicMock()
        mock_msg_resp.status_code = 400
        mock_msg_resp.text = '{"code": 40034105, "message": "主动消息失败, 无权限"}'
        mock_post.return_value = mock_msg_resp

        ok, err = qq_bot.send_group_msg("mock_group_openid", "测试内容")
        self.assertFalse(ok)
        self.assertIn("40034105", err)
        self.assertIn("允许机器人主动在群聊内发言", err)

    @patch("notifications.qq_bot.send_group_msg")
    def test_notify_run_success(self, mock_send):
        """测试成功打卡消息生成并分发"""
        mock_send.return_value = (True, "QQ 机器人群聊消息已发送")
        qq_bot.notify_run_success(
            target_id="test_group_openid",
            notify_type="group",
            username="张三",
            mileage=2.5,
            time_minutes=15.2,
            raw_res="配速 6'00",
            face_info="比对达标"
        )
        mock_send.assert_called_once()
        args = mock_send.call_args[0]
        self.assertEqual(args[0], "test_group_openid")
        self.assertIn("云运动打卡成功", args[1])
        self.assertIn("张三", args[1])
        self.assertIn("2.5 公里", args[1])


if __name__ == "__main__":
    unittest.main()
