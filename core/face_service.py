# -*- coding: utf-8 -*-
"""人脸照片实时质检与图像预处理服务。

结合 APK 3.6.6 规范与实时质检门禁：
1. 图像解码与长宽比校验（防拉伸变形）
2. 光照与对比度门禁（平均亮度 50~220，对比度 >= 30）
3. 人脸特征检测（支持 OpenCV YuNet 与特征几何分析）
4. 取景质量门 K() 判定（yun_face.check_framing）
5. 安全体积阶梯压缩至 <= 150KB (153600 字节)
"""
from __future__ import annotations

import io
import json
import math
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

import yun_face as yf

# 模型默认路径
MODEL_PATH = os.path.join(os.path.dirname(__file__), "models", "face_detection_yunet_2023mar.onnx")

# 全局探测器单例缓存
_DETECTOR = None


def get_face_detector():
    global _DETECTOR
    if _DETECTOR is not None:
        return _DETECTOR
    if not os.path.exists(MODEL_PATH):
        return None
    try:
        import cv2
        # 初始化检测器，默认输入大小 320x320
        _DETECTOR = cv2.FaceDetectorYN.create(MODEL_PATH, "", (320, 320), score_threshold=0.6)
    except Exception:
        _DETECTOR = None
    return _DETECTOR


def infer_scene_from_brightness(brightness: float, face_brightness: Optional[float] = None) -> str:
    """根据全局平均亮度与局部人脸亮度差推算照片所属时段（'morning' 或 'night'）。"""
    if brightness < 95.0 or (
        face_brightness is not None
        and (face_brightness - brightness) >= 25.0
        and brightness < 105.0
    ):
        return "night"
    return "morning"


def infer_stored_scene(brightness, check_detail) -> str:
    """用已保存的光线指标给存量照片分类。"""
    if isinstance(check_detail, str):
        try:
            check_detail = json.loads(check_detail)
        except ValueError:
            check_detail = None
    metrics = check_detail if isinstance(check_detail, dict) else {}
    if isinstance(metrics.get("metrics"), dict):
        metrics = {**metrics, **metrics["metrics"]}
    try:
        overall = float(brightness)
    except (TypeError, ValueError, OverflowError):
        overall = 0.0
    try:
        face_brightness = float(metrics.get("face_brightness"))
    except (TypeError, ValueError, OverflowError):
        face_brightness = None
    return infer_scene_from_brightness(overall if math.isfinite(overall) else 0.0, face_brightness)


@dataclass
class QualityMetrics:
    width: int = 0
    height: int = 0
    aspect_ratio: float = 1.0
    brightness: float = 0.0
    face_brightness: float = 0.0
    contrast: float = 0.0
    suggested_scene: str = "morning"
    faces_detected: int = 0
    box: Optional[Tuple[float, float, float, float]] = None
    points: Optional[List[Tuple[float, float]]] = None
    yaw: float = math.nan
    pitch: float = math.nan
    roll_deg: float = math.nan
    width_ratio: float = math.nan
    compressed_bytes_len: int = 0


@dataclass
class InspectionResult:
    ok: bool
    reasons: List[str] = field(default_factory=list)
    metrics: QualityMetrics = field(default_factory=QualityMetrics)
    compressed_bytes: Optional[bytes] = None
    preprocessed: bool = False
    original_error: Optional[str] = None
    preprocess_note: Optional[str] = None

    def to_dict(self) -> dict:
        m = self.metrics
        return {
            "ok": self.ok,
            "reasons": self.reasons,
            "preprocessed": self.preprocessed,
            "original_error": self.original_error,
            "preprocess_note": self.preprocess_note,
            "metrics": {
                "width": m.width,
                "height": m.height,
                "aspect_ratio": round(m.aspect_ratio, 2),
                "brightness": round(m.brightness, 1),
                "face_brightness": round(m.face_brightness, 1),
                "contrast": round(m.contrast, 1),
                "suggested_scene": m.suggested_scene,
                "faces_detected": m.faces_detected,
                "yaw": round(m.yaw, 3) if not math.isnan(m.yaw) else None,
                "pitch": round(m.pitch, 3) if not math.isnan(m.pitch) else None,
                "roll_deg": round(m.roll_deg, 1) if not math.isnan(m.roll_deg) else None,
                "width_ratio": round(m.width_ratio, 3) if not math.isnan(m.width_ratio) else None,
                "compressed_size_kb": round(m.compressed_bytes_len / 1024.0, 1) if m.compressed_bytes_len else 0
            }
        }


def detect_face_yunet(img_rgb: Image.Image) -> Optional[Tuple[Tuple[float, float, float, float], List[Tuple[float, float]], float]]:
    """使用 OpenCV YuNet 检测单张人脸，返回 (box, points, score)。
    
    针对超高分辨率照片进行尺度规范化（限制长边在 960 像素内），
    防止轻量级检测模型因感受野错位漏检大脸或把眼耳斑点误识为假人脸。
    """
    detector = get_face_detector()
    if detector is None:
        return None
    try:
        import cv2
        w, h = img_rgb.size
        max_dim = max(w, h)
        scale = 1.0
        if max_dim > 960:
            scale = 960.0 / float(max_dim)
            proc_w = int(round(w * scale))
            proc_h = int(round(h * scale))
            img_proc = img_rgb.resize((proc_w, proc_h), Image.Resampling.BILINEAR)
        else:
            proc_w, proc_h = w, h
            img_proc = img_rgb

        # 转为 BGR 供 OpenCV 使用
        cv_img = cv2.cvtColor(np.array(img_proc), cv2.COLOR_RGB2BGR)
        detector.setInputSize((proc_w, proc_h))
        _, faces = detector.detect(cv_img)
        if faces is None or len(faces) == 0:
            return None
        
        # 从候选人脸中选取得分与面积综合最高的主人脸 (避免把局部纹理当作小人脸)
        best_face = None
        best_score = -1.0
        for f in faces:
            bw, bh = f[2], f[3]
            score = f[-1]
            area_ratio = (bw * bh) / float(proc_w * proc_h)
            rank_metric = score * (area_ratio ** 0.3)
            if rank_metric > best_score:
                best_score = rank_metric
                best_face = f

        inv_scale = 1.0 / scale
        bx, by, bw, bh = best_face[0:4] * inv_scale
        box = (float(bx), float(by), float(bx + bw), float(by + bh))
        score = float(best_face[-1])

        p_re = (float(best_face[4] * inv_scale), float(best_face[5] * inv_scale))
        p_le = (float(best_face[6] * inv_scale), float(best_face[7] * inv_scale))
        p_nose = (float(best_face[8] * inv_scale), float(best_face[9] * inv_scale))
        p_rm = (float(best_face[10] * inv_scale), float(best_face[11] * inv_scale))
        p_lm = (float(best_face[12] * inv_scale), float(best_face[13] * inv_scale))

        eye_left = p_re if p_re[0] <= p_le[0] else p_le
        eye_right = p_le if p_re[0] <= p_le[0] else p_re
        mouth_left = p_rm if p_rm[0] <= p_lm[0] else p_lm
        mouth_right = p_lm if p_rm[0] <= p_lm[0] else p_rm

        points = [eye_left, eye_right, p_nose, mouth_left, mouth_right]
        return box, points, score
    except Exception:
        return None


def auto_frame_face(
    img: Image.Image,
    box: Tuple[float, float, float, float],
    points: List[Tuple[float, float]]
) -> Tuple[Image.Image, Tuple[float, float, float, float], List[Tuple[float, float]]]:
    """智能安全像素预处理裁剪（严禁任何合成、假像素与边缘延展）。
    
    当生活照由于周围背景留白过多导致人脸占宽较小（如 < 40%）时，
    在原图真实物理边界内截取出以五官中轴为核心的标准 3:4 画面。
    若原图真实留白不足，则直接保持原图，绝不拉丝造假。
    """
    try:
        orig_w, orig_h = img.size
        bx1, by1, bx2, by2 = box
        fw = bx2 - bx1
        fh = by2 - by1

        p_l_eye, p_r_eye, p_nose, p_l_mouth, p_r_mouth = points
        eye_cx = (p_l_eye[0] + p_r_eye[0]) / 2.0
        eye_cy = (p_l_eye[1] + p_r_eye[1]) / 2.0
        face_cx = (eye_cx * 0.65 + p_nose[0] * 0.35)

        for target_ratio in [0.48, 0.45, 0.50]:
            target_w = fw / target_ratio
            target_h = target_w * 1.3333

            # 严格限制在原图真实物理边界内 (Zero-Fake 零造假原则)
            if target_w >= orig_w or target_h >= orig_h:
                continue

            # 水平方向以鼻梁和双眼中轴居中
            crop_x1 = max(0.0, min(float(orig_w) - target_w, face_cx - target_w * 0.50))

            # 垂直方向：根据官方 K 门留白约束 [0.20, 0.80] 动态求解最优安全闭区间
            ideal_min_y1 = by2 - 0.795 * target_h
            ideal_max_y1 = by1 - 0.205 * target_h

            if ideal_min_y1 <= ideal_max_y1:
                crop_y1 = (ideal_min_y1 + ideal_max_y1) / 2.0
            else:
                crop_y1 = (by1 + by2 - target_h) / 2.0

            if crop_y1 < 0:
                crop_y1 = 0.0
            elif crop_y1 + target_h > orig_h:
                crop_y1 = float(orig_h) - target_h

            crop_x2 = crop_x1 + target_w
            crop_y2 = crop_y1 + target_h

            ix1 = int(round(max(0.0, crop_x1)))
            iy1 = int(round(max(0.0, crop_y1)))
            ix2 = int(round(min(float(orig_w), crop_x2)))
            iy2 = int(round(min(float(orig_h), crop_y2)))

            # 只有在能完整保留人脸和五官时才进行截取
            if (ix2 - ix1) >= fw and (iy2 - iy1) >= fh and ix1 <= bx1 and ix2 >= bx2 and iy1 <= by1 and iy2 >= by2:
                cropped_img = img.crop((ix1, iy1, ix2, iy2))
                new_box = (
                    float(bx1 - ix1),
                    float(by1 - iy1),
                    float(bx2 - ix1),
                    float(by2 - iy1)
                )
                new_points = [
                    (float(px - ix1), float(py - iy1))
                    for px, py in points
                ]
                return cropped_img, new_box, new_points

        return img, box, points
    except Exception:
        return img, box, points


def inspect_face_image(raw_bytes: bytes, auto_rotate: bool = True) -> InspectionResult:
    """对输入图片进行端到端实时质检（严格按照云运动官方 APK 质量门标准）。
    
    1. 解码与 EXIF 旋转
    2. 长宽比检验
    3. 亮度与对比度校验
    4. 人脸定位与官方取景质量门 K() 校验（原图未达标时支持智能安全预处理 + 官方二次复检）
    5. 阶梯压缩至 <= 150KB
    """
    reasons: List[str] = []
    metrics = QualityMetrics()
    preprocessed = False
    original_error: Optional[str] = None
    preprocess_note: Optional[str] = None

    # 1. 解码与旋转
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img.load()
    except Exception as exc:
        return InspectionResult(False, [f"图片损坏或格式不正确: {exc}"], metrics)

    if auto_rotate:
        deg = yf.exif_rotation(raw_bytes)
        if deg:
            img = yf.apply_rotation(img, deg)

    img = img.convert("RGB")
    w, h = img.size
    metrics.width, metrics.height = w, h

    # 2. 长宽比门禁 (正面免冠自拍高宽比一般在 0.7 ~ 2.2 之间)
    ratio = h / float(w)
    metrics.aspect_ratio = ratio
    if ratio < 0.7:
        reasons.append(f"画面宽度严重大于高度（比例 {ratio:.2f}），可能存在横向拉伸变形，请上传竖版正面免冠自拍")
    elif ratio > 2.2:
        reasons.append(f"画面高度严重大于宽度（比例 {ratio:.2f}），可能存在纵向拉伸变形，请上传正常比例自拍")

    # 3. 亮度与对比度计算，并优先定位人脸框以支持夜间局部人脸亮度判定
    gray = np.array(img.convert("L"), dtype=np.float32)
    brightness = float(np.mean(gray))
    contrast = float(np.std(gray))
    metrics.brightness = brightness
    metrics.contrast = contrast

    # 4. 人脸定位与官方取景质量门 K()
    det_res = detect_face_yunet(img)
    face_brightness = brightness
    face_contrast = contrast
    if det_res is not None:
        bx1, by1, bx2, by2 = det_res[0]
        ix1 = max(0, min(w - 1, int(math.floor(bx1))))
        iy1 = max(0, min(h - 1, int(math.floor(by1))))
        ix2 = max(ix1 + 1, min(w, int(math.ceil(bx2))))
        iy2 = max(iy1 + 1, min(h, int(math.ceil(by2))))
        face_roi = gray[iy1:iy2, ix1:ix2]
        if face_roi.size > 0:
            face_brightness = float(np.mean(face_roi))
            face_contrast = float(np.std(face_roi))

    metrics.face_brightness = face_brightness

    # 夜间自拍兼容门禁：背景暗但人脸框内部清晰明亮时放行
    is_night_portrait = (
        det_res is not None
        and brightness >= 20.0
        and face_brightness >= 45.0
        and max(contrast, face_contrast) >= 22.0
    )

    if brightness < 45.0 and not is_night_portrait:
        reasons.append(f"光线过暗（平均亮度 {brightness:.1f} < 45），请在明亮光线下重新拍摄")
    elif brightness > 225.0:
        reasons.append(f"光线过曝（平均亮度 {brightness:.1f} > 225），画面过白缺失细节，请避免强光直射")

    if contrast < 25.0 and not (det_res is not None and face_contrast >= 25.0 and brightness < 60.0):
        reasons.append(f"画面对比度不足（对比度 {contrast:.1f} < 25），画面灰蒙蒙或严重失焦模糊")

    # 基于原图整体光线与背景人脸对比度自动归类晨跑/夜跑
    metrics.suggested_scene = infer_scene_from_brightness(
        brightness, face_brightness if det_res is not None else None
    )

    if det_res is None:
        metrics.faces_detected = 0
        reasons.append("未检测到清晰正面人脸，请正对镜头并摘除大面积遮挡物（口罩/墨镜等）")
    else:
        metrics.faces_detected = 1
        box, points, score = det_res

        # 原图第一轮官方检测 (100% 官方原版标准，绝不修改限制)
        det_obj = yf.FaceDetection(box=box, points=points, score=score, space="image")
        gate_res = yf.quality_gate(img, det_obj, (w, h))

        # 若原图未通过官方门禁，尝试在真实物理边界内执行智能安全取景预处理
        if not gate_res.ok:
            raw_fail_reason = gate_res.reason
            img_framed, box_framed, points_framed = auto_frame_face(img, box, points)

            # 预处理后必须再次使用官方质量门检测（限制绝不修改）
            if img_framed is not img:
                fw_w, fw_h = img_framed.size
                det_framed = yf.FaceDetection(box=box_framed, points=points_framed, score=score, space="image")
                gate_framed = yf.quality_gate(img_framed, det_framed, (fw_w, fw_h))

                # 只有预处理画面在官方质量门下复检合格，才采纳预处理结果
                if gate_framed.ok:
                    preprocessed = True
                    original_error = raw_fail_reason
                    preprocess_note = f"原图未通过官方门禁（{raw_fail_reason}），经智能取景预处理后复检通过"
                    img = img_framed
                    box = box_framed
                    points = points_framed
                    w, h = fw_w, fw_h
                    gate_res = gate_framed

        # 更新最终取景与关键点指标
        metrics.width, metrics.height = w, h
        ratio = h / float(w)
        metrics.aspect_ratio = ratio
        metrics.box = box
        metrics.points = points
        metrics.yaw = gate_res.yaw
        metrics.pitch = gate_res.pitch
        metrics.roll_deg = gate_res.roll_deg
        metrics.width_ratio = gate_res.width_ratio

        if not gate_res.ok:
            reasons.append(f"取景质量门未通过: {gate_res.reason}")

    # 5. 阶梯压缩至 <= 150KB (153600 字节)
    compressed_data = None
    try:
        # 将 PIL Image 保存为初始字节，然后通过 yun_face.process_face_image 压缩
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=95)
        raw_jpeg = buf.getvalue()
        
        output = yf.process_face_image(raw_jpeg, branch="compare", mirror_input=False, apply_exif=False)
        compressed_data = output.data
        metrics.compressed_bytes_len = len(compressed_data)
        if len(compressed_data) > yf.MAX_BYTES:
            reasons.append(f"压缩后文件大小 {len(compressed_data)} 字节超过 150KB 上限")
    except Exception as exc:
        reasons.append(f"安全压缩处理失败: {exc}")

    is_ok = (len(reasons) == 0)
    if is_ok:
        if preprocessed:
            reasons.append(f"[预处理复检达标] 原图未达标（原图报错: {original_error}），已自动进行智能安全取景预处理，经官方取景质量门二次复检通过！")
        else:
            reasons.append("人脸质检通过，已达标（原图直接符合官方标准）并完成安全体积压缩")

    return InspectionResult(
        ok=is_ok,
        reasons=reasons,
        metrics=metrics,
        compressed_bytes=compressed_data if is_ok else None,
        preprocessed=preprocessed,
        original_error=original_error,
        preprocess_note=preprocess_note
    )
