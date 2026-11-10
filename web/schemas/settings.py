from typing import Optional
from pydantic import BaseModel

class SystemConfigUpdate(BaseModel):
    web_admin_username: str = "admin"
    web_admin_password: str = "admin"
    qq_bot_app_id: Optional[str] = None
    qq_bot_app_secret: Optional[str] = None
    tg_bot_token: Optional[str] = None
    tg_bot_proxy: Optional[str] = None
    yun_public_key: str = "BDdKFsuBf51UObke1pEgfER17biBg/5r8slqE4s8oOa8lVesWgIUxsRc+AmZ72GcuJ56f7avnyJe3CJY4n00LU4="
    yun_private_key: str = "P3s0+rMuY4Nt5cUWuOCjMhDzVNdom+W0RvdV6ngM+/E="
    yun_cipherkey: str = "JXhWGZjmhhXN+nt8nLpNxA=="
    yun_cipherkey_encrypted: str = "BGfbsG9EkXz5KeCva8E0MisBeS6bhBEDId3VXeIuBoiBMZU0Mosv7PqKsvqxZ3PjkUlsjzh09Se629SWW45XP4TIUeXoLpYzgk5fAMbg0VNVnXuLH9xVzdHAeM+1qJrgvwwkwio85/DnrP1aArvVQrw3N4xd5tugqQ=="
    yun_md5key: str = "pie0hDSfMRINRXc7s1UIXfkE"
    yun_platform: str = "android"
    yun_app_edition: Optional[str] = None
    yun_school_login_url: str = "appLogin"
    run_cadence_min_offset: str = "30"
    run_cadence_max_offset: str = "-150"
    run_split_count: int = 10
    run_strides: str = "0.8"
    run_enable_coord_drift: bool = True
    run_coord_drift_meters: float = 3.0
    run_enable_duration_random: bool = True
    run_enable_cadence_random: bool = True
