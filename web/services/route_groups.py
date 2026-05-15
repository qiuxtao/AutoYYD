import json
import math
import os
import shutil
from pathlib import Path


TASKS_DIR = Path("data/tasks")


def is_invalid_name(name: str) -> bool:
    return ".." in name or "/" in name or "\\" in name


def ensure_tasks_dir():
    TASKS_DIR.mkdir(parents=True, exist_ok=True)


def route_group_path(group_name: str) -> Path:
    return TASKS_DIR / group_name


def route_file_path(group_name: str, filename: str) -> Path:
    return route_group_path(group_name) / filename


def normalize_json_filename(filename: str) -> str:
    return filename if filename.endswith(".json") else f"{filename}.json"


def build_route_file_summary(path: Path) -> dict:
    size = path.stat().st_size
    duration = 0
    recode_pace = 0
    recode_mileage = 0
    recode_cadence = 0

    try:
        with path.open("r", encoding="utf-8") as jf:
            jdata = json.load(jf)
            res_data = jdata.get("data", {})
            duration = float(res_data.get("duration", 0)) / 60.0
            recode_pace = float(res_data.get("recodePace", 0))
            recode_mileage = float(res_data.get("recordMileage", 0))
            recode_cadence = res_data.get("recodeCadence", 0)
    except Exception:
        pass

    return {
        "filename": path.name,
        "size_kb": round(size / 1024, 2),
        "duration": duration,
        "recode_pace": recode_pace,
        "recode_mileage": recode_mileage,
        "recode_cadence": recode_cadence,
    }


def list_routes_in_path(group_path: Path) -> list[dict]:
    files = []
    for item in os.listdir(group_path):
        if item.endswith(".json"):
            path = group_path / item
            if path.exists():
                files.append(build_route_file_summary(path))
    return files


def list_route_groups() -> list[dict]:
    ensure_tasks_dir()
    groups = []

    for item in os.listdir(TASKS_DIR):
        item_path = TASKS_DIR / item
        if not item_path.exists() or not item_path.is_dir():
            continue

        try:
            files_info = list_routes_in_path(item_path)
        except (OSError, IOError):
            continue

        groups.append({
            "name": item,
            "count": len(files_info),
            "routes": files_info,
        })

    return groups


def create_route_group(name: str) -> tuple[bool, str]:
    name = name.strip()
    if is_invalid_name(name):
        return False, "非法名称"

    group_path = route_group_path(name)
    if group_path.exists():
        return False, "该线路组已存在"

    group_path.mkdir(parents=True)
    return True, ""


def get_route_detail(group_name: str, filename: str) -> tuple[bool, str, dict | None]:
    if is_invalid_name(group_name) or is_invalid_name(filename):
        return False, "非法路径", None

    path = route_file_path(group_name, filename)
    if not path.exists():
        return False, "线路不存在", None

    try:
        with path.open("r", encoding="utf-8") as f:
            return True, "", json.load(f)
    except Exception as e:
        return False, str(e), None


def calculate_distance(lat1, lon1, lat2, lon2):
    radius_meters = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi, dlam = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return radius_meters * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def parse_route_coords(points: list[dict]) -> list[tuple[float, float]]:
    coords = []
    for point in points:
        raw_point = point.get("point", "")
        if raw_point and "," in raw_point:
            try:
                lng, lat = raw_point.split(",", 1)
                coords.append((float(lat), float(lng)))
            except Exception:
                pass
    return coords


def is_similar_route(points_a, points_b, max_avg_offset=30):
    coords_a = parse_route_coords(points_a)
    coords_b = parse_route_coords(points_b)

    if not coords_a or not coords_b:
        return False
    if abs(len(coords_a) - len(coords_b)) > max(5, len(coords_a) * 0.05):
        return False

    point_count = min(len(coords_a), len(coords_b))
    total_dist = sum(
        calculate_distance(coords_a[i][0], coords_a[i][1], coords_b[i][0], coords_b[i][1])
        for i in range(point_count)
    )
    return (total_dist / point_count) <= max_avg_offset


def find_duplicate_route(group_path: Path, new_points: list[dict]) -> str:
    if not new_points:
        return ""

    for existing_file in os.listdir(group_path):
        if not existing_file.endswith(".json"):
            continue

        existing_path = group_path / existing_file
        try:
            with existing_path.open("r", encoding="utf-8") as ef:
                existing_data = json.load(ef)
                existing_points = existing_data.get("data", {}).get("pointsList", [])
                if not existing_points:
                    continue
                if new_points == existing_points:
                    return f"检测到重复路线：该轨迹与组内已存在的 [{existing_file}] 完全相同，已拦截导入。"
                if is_similar_route(new_points, existing_points, max_avg_offset=30):
                    return f"检测到高度相似路线（偏移过小）：该轨迹与已存在的 [{existing_file}] 形状雷同，已被拦截。"
        except Exception:
            pass

    return ""


def save_route_to_group(group_name: str, filename: str, content: dict) -> tuple[bool, str]:
    if is_invalid_name(group_name) or is_invalid_name(filename):
        return False, "非法路径"

    group_path = route_group_path(group_name)
    group_path.mkdir(parents=True, exist_ok=True)

    try:
        duplicate_message = find_duplicate_route(group_path, content.get("data", {}).get("pointsList", []))
        if duplicate_message:
            return False, duplicate_message
    except Exception as e:
        print(f"路线重复检测异常: {e}")

    path = group_path / normalize_json_filename(filename)
    try:
        with path.open("w", encoding="utf-8") as f:
            json.dump(content, f, ensure_ascii=False, indent=2)
        return True, ""
    except Exception as e:
        return False, str(e)


def rename_route_file(group_name: str, filename: str, new_name: str) -> tuple[bool, str]:
    if is_invalid_name(group_name) or is_invalid_name(filename) or is_invalid_name(new_name):
        return False, "非法路径"

    old_path = route_file_path(group_name, filename)
    new_path = route_group_path(group_name) / normalize_json_filename(new_name)
    if not old_path.exists():
        return False, "原线路不存在"

    try:
        old_path.rename(new_path)
        return True, ""
    except Exception as e:
        return False, str(e)


def delete_route_file(group_name: str, filename: str) -> tuple[bool, str]:
    if is_invalid_name(group_name) or is_invalid_name(filename):
        return False, "非法路径"

    path = route_file_path(group_name, filename)
    if path.exists():
        path.unlink()
        return True, ""

    return False, "线路不存在"


def delete_route_group(group_name: str) -> tuple[bool, str]:
    if ".." in group_name:
        return False, "非法路径"

    group_path = route_group_path(group_name)
    if not group_path.exists():
        return False, "线路组不存在"

    try:
        shutil.rmtree(group_path)
        return True, ""
    except OSError:
        try:
            for item in os.listdir(group_path):
                path = group_path / item
                if path.is_file():
                    path.unlink()
            return True, ""
        except Exception as e:
            return False, f"清空线路组内容失败: {e}"
    except Exception as e:
        return False, f"删除失败: {e}"
