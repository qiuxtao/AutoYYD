import unittest
from unittest.mock import AsyncMock, patch, MagicMock
import core.version
from core.version import (
    _is_valid_version,
    fetch_latest_app_edition,
    get_latest_app_version,
    get_latest_app_version_sync,
    FALLBACK_APP_EDITION,
)


class TestVersionAutoFetch(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        core.version._cached_app_edition = None
        core.version._last_fetch_timestamp = 0.0

    def test_valid_version(self):
        self.assertTrue(_is_valid_version("3.6.7"))
        self.assertTrue(_is_valid_version("3.6.6"))
        self.assertTrue(_is_valid_version("4.0.0"))
        self.assertFalse(_is_valid_version(""))
        self.assertFalse(_is_valid_version("invalid"))
        self.assertFalse(_is_valid_version(None))
        self.assertFalse(_is_valid_version("v3.6.7"))

    async def test_get_latest_app_version_fallback_on_network_error(self):
        # 模拟所有网络抓取都失败的情况
        with patch("core.version.fetch_latest_app_edition", new=AsyncMock(return_value=None)):
            mock_db = MagicMock()
            mock_config = MagicMock()
            mock_config.yun_app_edition = "3.6.5"
            with patch("web.models.get_or_create_system_config", return_value=mock_config):
                ver = await get_latest_app_version(db=mock_db, force_refresh=True, fallback_version="3.6.6")
                self.assertEqual(ver, "3.6.5")

    async def test_get_latest_app_version_success_updates_db(self):
        # 模拟抓取到最新版本 3.6.8
        with patch("core.version.fetch_latest_app_edition", new=AsyncMock(return_value="3.6.8")):
            mock_db = MagicMock()
            mock_config = MagicMock()
            mock_config.yun_app_edition = "3.6.7"
            with patch("web.models.get_or_create_system_config", return_value=mock_config):
                ver = await get_latest_app_version(db=mock_db, force_refresh=True)
                self.assertEqual(ver, "3.6.8")
                self.assertEqual(mock_config.yun_app_edition, "3.6.8")
                mock_db.commit.assert_called_once()

    def test_get_latest_app_version_sync(self):
        mock_db = MagicMock()
        mock_config = MagicMock()
        mock_config.yun_app_edition = "3.6.7"
        with patch("web.models.get_or_create_system_config", return_value=mock_config):
            ver = get_latest_app_version_sync(db=mock_db)
            self.assertEqual(ver, "3.6.7")

    async def test_real_network_fetch_if_online(self):
        # 实际网络探测测试（如果网络畅通，应返回非空合法版本）
        ver = await fetch_latest_app_edition(timeout=6.0)
        if ver:
            self.assertTrue(_is_valid_version(ver))
            self.assertGreaterEqual(len(ver.split(".")), 2)


if __name__ == "__main__":
    unittest.main()
