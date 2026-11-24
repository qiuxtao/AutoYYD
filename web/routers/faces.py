# -*- coding: utf-8 -*-
"""用户人脸照片管理 API 路由。

支持人脸照片列表查询、实时质检上传、预览与删除。
"""
import json
import os
import hashlib
import time
import uuid
from datetime import datetime
from typing import List
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session

from core.face_service import infer_scene_from_brightness, infer_stored_scene, inspect_face_image
from web import models
from web.database import get_db
from web.dependencies import check_admin

router = APIRouter(prefix="/api/users", tags=["Faces"])

FACES_BASE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "faces")
VALID_FACE_SCENES = ("morning", "night")


def _face_scene(face) -> str:
    scene = (face.scene_type or "").strip().lower()
    if scene in VALID_FACE_SCENES:
        return scene
    return infer_stored_scene(face.brightness, face.check_detail)


def _compute_face_scene_counts(faces) -> dict:
    """汇总指定用户可用的白天与夜间照片。"""
    counts = dict.fromkeys(VALID_FACE_SCENES, 0)
    for f in faces:
        if f.is_qualified and os.path.isfile(get_face_abs_path(f.file_path)):
            counts[_face_scene(f)] += 1
    return {
        "morning_count": counts["morning"],
        "night_count": counts["night"],
        "morning_only_count": counts["morning"],
        "night_only_count": counts["night"],
    }


def get_face_abs_path(file_path: str) -> str:
    """安全解析人脸文件的绝对路径，处理跨平台斜杠与路径穿越。"""
    project_root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    clean_path = (file_path or "").replace("\\", "/").lstrip("/")
    return os.path.normpath(os.path.join(project_root, "data", clean_path))


@router.get("/{user_id}/faces")
def get_user_faces(
    user_id: int,
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    """获取指定用户绑定的全部人脸照片及质检指标。"""
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        return JSONResponse({"success": False, "message": "用户不存在"}, status_code=404)

    faces = db.query(models.UserFace).filter(models.UserFace.user_id == user_id).order_by(models.UserFace.id.desc()).all()
    face_list = []
    for f in faces:
        detail_obj = {}
        if f.check_detail:
            try:
                detail_obj = json.loads(f.check_detail)
            except Exception:
                detail_obj = {}

        abs_path = get_face_abs_path(f.file_path)
        file_exists = os.path.isfile(abs_path)

        face_list.append({
            "id": f.id,
            "filename": f.filename,
            "file_size_kb": f.file_size_kb,
            "width": f.width,
            "height": f.height,
            "aspect_ratio": f.aspect_ratio,
            "brightness": f.brightness,
            "contrast": f.contrast,
            "is_qualified": f.is_qualified,
            "scene_type": _face_scene(f),
            "use_count": getattr(f, "use_count", 0) or 0,
            "last_used_at": f.last_used_at.strftime("%Y-%m-%d %H:%M:%S") if getattr(f, "last_used_at", None) else "",
            "file_hash": getattr(f, "file_hash", "") or "",
            "check_detail": detail_obj,
            "created_at": f.created_at.strftime("%Y-%m-%d %H:%M:%S") if f.created_at else "",
            "preview_url": f"/api/users/{user_id}/faces/{f.id}/preview",
            "file_exists": file_exists
        })

    scene_counts = _compute_face_scene_counts(faces)
    return {
        "success": True,
        "user_id": user.id,
        "username": user.username,
        "faces": face_list,
        "count": len(face_list),
        "max_limit": None,
        **scene_counts
    }


@router.post("/{user_id}/faces/upload")
async def upload_user_faces(
    user_id: int,
    files: List[UploadFile] = File(...),
    scene_type: str = Form("auto"),
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    """批量或单张上传人脸照片，逐一执行实时质检门禁（形变/亮度/对比度/K门取景/阶梯压缩），合格后持久化落盘。"""
    requested_scene = (scene_type or "auto").strip().lower()
    if requested_scene not in VALID_FACE_SCENES:
        requested_scene = "auto"

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        return JSONResponse({"success": False, "message": "用户不存在"}, status_code=404)

    if not files:
        return JSONResponse({"success": False, "message": "请选择至少一张照片"}, status_code=400)

    if len(files) > 50:
        return JSONResponse({
            "success": False,
            "message": f"单次批量上传最多支持 50 张照片，本次共选择了 {len(files)} 张，请分批上传"
        }, status_code=400)

    user_face_dir = os.path.join(FACES_BASE_DIR, str(user_id))
    os.makedirs(user_face_dir, exist_ok=True)

    results = []
    success_count = 0
    duplicate_count = 0
    failed_count = 0

    for file in files:
        raw_content = await file.read()
        if not raw_content:
            results.append({
                "filename": file.filename or "未知文件",
                "success": False,
                "is_duplicate": False,
                "reasons": ["上传文件内容为空"],
                "metrics": {}
            })
            failed_count += 1
            continue

        # 计算原始上传文件 SHA-256 哈希
        raw_sha256 = hashlib.sha256(raw_content).hexdigest()

        # 场景 A 查重：检查当前用户是否已存在完全一致的照片 (SHA-256 内容查重)
        dup_face = db.query(models.UserFace).filter(
            models.UserFace.user_id == user_id,
            models.UserFace.file_hash == raw_sha256
        ).first()

        if dup_face:
            results.append({
                "filename": file.filename or "未知文件",
                "success": False,
                "is_duplicate": True,
                "reasons": [f"该照片已存在于当前账号人脸库中（已绑定记录 #{dup_face.id}），无需重复上传"],
                "metrics": {}
            })
            duplicate_count += 1
            continue

        # 执行实时质检门禁
        inspection = inspect_face_image(raw_content)
        if not inspection.ok:
            results.append({
                "filename": file.filename or "未知文件",
                "success": False,
                "is_duplicate": False,
                "reasons": inspection.reasons,
                "metrics": inspection.to_dict().get("metrics", {})
            })
            failed_count += 1
            continue

        # 场景 A 兼容查重：若原图未直接命中，再次校验经标准化安全压缩后的 SHA-256（覆盖老版本回填数据）
        compressed_sha256 = hashlib.sha256(inspection.compressed_bytes).hexdigest()
        dup_comp = db.query(models.UserFace).filter(
            models.UserFace.user_id == user_id,
            models.UserFace.file_hash == compressed_sha256
        ).first()

        if dup_comp:
            results.append({
                "filename": file.filename or "未知文件",
                "success": False,
                "is_duplicate": True,
                "reasons": [f"该照片内容与已有记录 #{dup_comp.id} 完全一致，无需重复上传"],
                "metrics": {}
            })
            duplicate_count += 1
            continue

        # 质检通过：存储文件
        timestamp = int(time.time())
        unique_suffix = uuid.uuid4().hex[:6]
        saved_filename = f"face_{timestamp}_{unique_suffix}.jpg"
        abs_save_path = os.path.join(user_face_dir, saved_filename)
        rel_save_path = f"faces/{user_id}/{saved_filename}"

        with open(abs_save_path, "wb") as f_out:
            f_out.write(inspection.compressed_bytes)

        m = inspection.metrics
        compressed_kb = round(len(inspection.compressed_bytes) / 1024.0, 1)

        check_detail_dict = inspection.to_dict().get("metrics", {})
        check_detail_dict["preprocessed"] = inspection.preprocessed
        check_detail_dict["original_error"] = inspection.original_error
        check_detail_dict["preprocess_note"] = inspection.preprocess_note

        suggested = (getattr(m, "suggested_scene", "") or "").strip().lower()
        if suggested not in VALID_FACE_SCENES:
            suggested = infer_scene_from_brightness(m.brightness, getattr(m, "face_brightness", None))
        final_scene = suggested if requested_scene == "auto" else requested_scene

        face_record = models.UserFace(
            user_id=user_id,
            file_path=rel_save_path,
            filename=file.filename or saved_filename,
            file_size_kb=compressed_kb,
            file_hash=raw_sha256,
            width=m.width,
            height=m.height,
            aspect_ratio=round(m.aspect_ratio, 2),
            brightness=round(m.brightness, 1),
            contrast=round(m.contrast, 1),
            is_qualified=True,
            scene_type=final_scene,
            use_count=0,
            check_detail=json.dumps(check_detail_dict, ensure_ascii=False),
            created_at=datetime.now()
        )
        db.add(face_record)
        db.commit()
        db.refresh(face_record)

        results.append({
            "filename": file.filename or saved_filename,
            "success": True,
            "is_duplicate": False,
            "id": face_record.id,
            "file_size_kb": face_record.file_size_kb,
            "file_hash": face_record.file_hash,
            "width": face_record.width,
            "height": face_record.height,
            "brightness": face_record.brightness,
            "face_brightness": round(getattr(m, "face_brightness", m.brightness), 1),
            "contrast": face_record.contrast,
            "scene_type": face_record.scene_type,
            "suggested_scene": suggested,
            "preprocessed": inspection.preprocessed,
            "original_error": inspection.original_error,
            "preprocess_note": inspection.preprocess_note,
            "reasons": inspection.reasons,
            "preview_url": f"/api/users/{user_id}/faces/{face_record.id}/preview"
        })
        success_count += 1

    msg_parts = [f"处理完成：成功 {success_count} 张"]
    if duplicate_count > 0:
        msg_parts.append(f"跳过重复 {duplicate_count} 张")
    if failed_count > 0:
        msg_parts.append(f"未通过 {failed_count} 张")
    msg = "，".join(msg_parts)

    status_code = 200 if (success_count > 0 or duplicate_count > 0) else 400

    return JSONResponse({
        "success": success_count > 0,
        "message": msg,
        "total": len(files),
        "success_count": success_count,
        "duplicate_count": duplicate_count,
        "failed_count": failed_count,
        "results": results
    }, status_code=status_code)
@router.delete("/{user_id}/faces/{face_id}")
def delete_user_face(
    user_id: int,
    face_id: int,
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    """删除指定的人脸照片记录及物理文件。"""
    face = db.query(models.UserFace).filter(
        models.UserFace.id == face_id,
        models.UserFace.user_id == user_id
    ).first()
    if not face:
        return JSONResponse({"success": False, "message": "人脸记录不存在"}, status_code=404)

    # 尝试删除物理文件
    try:
        abs_path = get_face_abs_path(face.file_path)
        if os.path.isfile(abs_path):
            os.remove(abs_path)
    except Exception:
        pass

    db.delete(face)
    db.commit()

    return {"success": True, "message": "人脸照片已成功删除"}


@router.patch("/{user_id}/faces/{face_id}/scene")
@router.post("/{user_id}/faces/{face_id}/scene")
async def update_user_face_scene(
    user_id: int,
    face_id: int,
    request: Request,
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    """将指定人脸照片设为白天或夜间。"""
    face = db.query(models.UserFace).filter(
        models.UserFace.id == face_id,
        models.UserFace.user_id == user_id
    ).first()
    if not face:
        return JSONResponse({"success": False, "message": "人脸记录不存在"}, status_code=404)

    new_scene = ""
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        try:
            body = await request.json()
            new_scene = str(body.get("scene_type", "")).strip().lower()
        except Exception:
            new_scene = ""
    else:
        form = await request.form()
        new_scene = str(form.get("scene_type", "")).strip().lower()

    if new_scene not in VALID_FACE_SCENES:
        return JSONResponse(
            {"success": False, "message": "照片标签须为白天或夜间"},
            status_code=400
        )

    face.scene_type = new_scene
    try:
        detail = json.loads(face.check_detail) if face.check_detail else {}
        if not isinstance(detail, dict):
            detail = {}
    except Exception:
        detail = {}
    detail["scene_manual"] = True
    face.check_detail = json.dumps(detail, ensure_ascii=False)
    db.commit()
    db.refresh(face)

    all_faces = db.query(models.UserFace).filter(models.UserFace.user_id == user_id).all()
    counts = _compute_face_scene_counts(all_faces)

    return {
        "success": True,
        "message": "照片标签已更新",
        "face_id": face.id,
        "scene_type": face.scene_type,
        **counts
    }


@router.get("/{user_id}/faces/{face_id}/preview")
def preview_user_face(
    user_id: int,
    face_id: int,
    db: Session = Depends(get_db),
    _: bool = Depends(check_admin)
):
    """预览指定的人脸照片。"""
    face = db.query(models.UserFace).filter(
        models.UserFace.id == face_id,
        models.UserFace.user_id == user_id
    ).first()
    if not face:
        raise HTTPException(status_code=404, detail="人脸照片不存在")

    abs_path = get_face_abs_path(face.file_path)
    if not os.path.isfile(abs_path):
        raise HTTPException(status_code=404, detail="人脸物理文件不存在，可能在容器重建时未挂载数据卷或文件已被清理")

    return FileResponse(abs_path, media_type="image/jpeg")
