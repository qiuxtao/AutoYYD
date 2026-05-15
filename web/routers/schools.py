from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from core.yun import YunCore
from web import models
from web.database import get_db
from web.dependencies import check_admin

router = APIRouter()

GLOBAL_SCHOOLS_CACHE = []

async def load_schools_cache(db: Session):
    global GLOBAL_SCHOOLS_CACHE
    if GLOBAL_SCHOOLS_CACHE: return
    config = models.get_or_create_system_config(db)
    if not config:
        return
    
    app_edition = config.yun_app_edition
    cipherkey = config.yun_cipherkey
    cipherkeyencrypted = config.yun_cipherkey_encrypted
    md5key = config.yun_md5key
    from core.yun import YunCore
    suc, res = await YunCore.get_global_schools(app_edition, cipherkey, cipherkeyencrypted, md5key)
    if suc:
        GLOBAL_SCHOOLS_CACHE = res
@router.get("/api/schools")
async def get_schools_api(db: Session = Depends(get_db), _: bool = Depends(check_admin)):
    await load_schools_cache(db)
    from fastapi.responses import JSONResponse
    return JSONResponse({"success": True, "data": GLOBAL_SCHOOLS_CACHE})
