import json
import math
import random

METERS_PER_DEGREE_LAT = 111320.0
DEFAULT_COORD_DRIFT_METERS = 3.0
MAX_COORD_DRIFT_METERS = 15.0

# 加载 JSON 文件并提取经纬度
def load_json(filePath):
    with open(filePath, 'r', encoding='utf-8') as f:
        data = json.loads(f.read())
    return split_data(data)


def split_data(data):
    
    lonData = []
    latData = []

    # 遍历 pointsList 中的每一个点
    for point in data['data']['pointsList']:
        point_str = point['point']  
        lon, lat = map(float, point_str.split(','))  
        lonData.append(lon)
        latData.append(lat)
    
    return lonData, latData

# 计算两点之间的距离（使用 Haversine 公式） 
def haversine_distance(lat1, lon1, lat2, lon2):
    EARTH_RADIUS = 6371000 #地球半径 用于计算两点间距离
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    c = 2 * math.asin(math.sqrt(a))
    Distance = EARTH_RADIUS * c
    return  Distance
    #Chatgpt真好用啊#

def _normalise_drift_meters(value):
    try:
        meters = float(value)
    except (TypeError, ValueError):
        return DEFAULT_COORD_DRIFT_METERS

    if not math.isfinite(meters) or meters < 0:
        return DEFAULT_COORD_DRIFT_METERS
    return min(meters, MAX_COORD_DRIFT_METERS)


def _meters_per_degree_lng(lat):
    return max(1e-6, METERS_PER_DEGREE_LAT * math.cos(math.radians(lat)))


def _smooth_random_offsets(count, radius_meters):
    if count <= 0:
        return []
    if radius_meters <= 0:
        return [0.0] * count
    if count == 1:
        return [random.uniform(-radius_meters, radius_meters)]

    anchor_count = max(4, min(18, count // 8 + 2))
    anchors = [random.uniform(-radius_meters, radius_meters) for _ in range(anchor_count)]
    anchors[0] *= 0.35
    anchors[-1] *= 0.35

    offsets = []
    for index in range(count):
        position = index / (count - 1) * (anchor_count - 1)
        left = int(math.floor(position))
        right = min(left + 1, anchor_count - 1)
        local_t = position - left
        smooth_t = (1 - math.cos(local_t * math.pi)) / 2
        offsets.append(anchors[left] * (1 - smooth_t) + anchors[right] * smooth_t)
    return offsets


def _route_normal(coords, index):
    prev_index = max(0, index - 1)
    next_index = min(len(coords) - 1, index + 1)
    prev_lon, prev_lat = coords[prev_index]
    next_lon, next_lat = coords[next_index]
    _, lat = coords[index]

    dx = (next_lon - prev_lon) * _meters_per_degree_lng(lat)
    dy = (next_lat - prev_lat) * METERS_PER_DEGREE_LAT
    length = math.hypot(dx, dy)
    if length <= 1e-9:
        return 0.0, 0.0
    return -dy / length, dx / length


def apply_visual_coord_drift(points_list, drift_meters=DEFAULT_COORD_DRIFT_METERS):
    radius_meters = _normalise_drift_meters(drift_meters)
    if radius_meters <= 0 or len(points_list) < 2:
        return

    coords = []
    point_indexes = []
    for index, point in enumerate(points_list):
        point_str = point.get("point", "")
        parts = point_str.split(",")
        if len(parts) != 2:
            continue
        try:
            lon = float(parts[0])
            lat = float(parts[1])
        except ValueError:
            continue
        coords.append((lon, lat))
        point_indexes.append(index)

    if len(coords) < 2:
        return

    offsets = _smooth_random_offsets(len(coords), radius_meters)
    for local_index, offset_meters in enumerate(offsets):
        lon, lat = coords[local_index]
        normal_x, normal_y = _route_normal(coords, local_index)
        new_lon = lon + (normal_x * offset_meters) / _meters_per_degree_lng(lat)
        new_lat = lat + (normal_y * offset_meters) / METERS_PER_DEGREE_LAT
        points_list[point_indexes[local_index]]["point"] = f"{new_lon:.8f},{new_lat:.8f}"


def add_drift(data, enable_coord_drift=True, enable_duration_random=True, enable_cadence_random=True, coord_drift_meters=DEFAULT_COORD_DRIFT_METERS):
    """
    给坐标加上平滑的局部偏移，实现每次运行的轨迹视觉变化。
    """
    if enable_coord_drift:
        apply_visual_coord_drift(data['data']['pointsList'], coord_drift_meters)
        
    # 加入时间波动（随机正负 5% 的偏离值）
    dur_ratio = random.uniform(0.95, 1.05) if enable_duration_random else 1.0
    
    if 'duration' in data['data']:
        new_dur = int(float(data['data']['duration']) * dur_ratio)
        data['data']['duration'] = new_dur
        
        # 重新计算整体配速
        mileage = float(data['data'].get('recordMileage', 0))
        if mileage > 0:
            new_pace = (new_dur / 60.0) / mileage
            data['data']['recodePace'] = round(new_pace, 2)
            
    # 让步频也跟着随机波动一下（正负 5%）独立于耗时的波动
    if 'recodeCadence' in data['data']:
        orig_cadence = float(data['data']['recodeCadence'])
        cadence_factor = random.uniform(0.95, 1.05) if enable_cadence_random else 1.0
        data['data']['recodeCadence'] = int(orig_cadence * cadence_factor)
            
    # 等比例缩放每一个点上的耗时属性和瞬时速度
    for pt in data['data']['pointsList']:
        if 'runTime' in pt:
            pt['runTime'] = int(float(pt['runTime']) * dur_ratio)
        if 'speed' in pt:
            pt['speed'] = round(float(pt['speed']) / dur_ratio, 2)

    # recordMileage 保留原始云端值，不覆写，避免 Haversine 与云端算法的里程偏差

    return data

if __name__ == '__main__':
    print("此脚本用于对已有的tasklist进行少量偏移、步频配速重新随机、并写回到原json中")
    print("不建议直接使用，建议在main中自动调用")
    print("对一个json的累计更改可能会导致路线鬼畜.")
    pos_choice = input("你需要修改哪一个校区tasklist？(1.翡翠湖 2.屯溪路 3.其他)")

    path = "./tasks_fch/" if pos_choice == "1" else "./tasks_txl/" if pos_choice == "2" else "./tasks_else/"
    chi = input("选择要更改的文件: ")

    FilePath = os.path.join(path, "tasklist_" + chi + ".json")
    drift = random.uniform(-0.000000001, 0.000000001)
    lonData, latData = load_json(FilePath)

    for index in range(len(lonData)):
        lonData[index] += drift
    for index in range(len(latData)):
        latData[index] += drift

    #计算总距离
    Distance = 0.0
    for index in range(len(lonData) - 1):
        Distance += haversine_distance(latData[index], lonData[index], latData[index + 1], lonData[index + 1])
    Distance = round(Distance / 10) / 100
    # 生成修改后的坐标列表
    ChangedData = [f"{lon},{lat}" for lon, lat in zip(lonData, latData)]

    with open(FilePath, 'r+', encoding='utf-8') as f:
        jsondata = json.load(f)
        for i in range(min(len(ChangedData), len(jsondata['data']['pointsList']))):
            jsondata['data']['pointsList'][i]['point'] = ChangedData[i]
        jsondata['data']['recordMileage'] = Distance
        # 重置文件指针并写回修改后的 JSON 数据
        f.seek(0)
        json.dump(jsondata, f, indent=4, ensure_ascii=False)
        f.truncate()  
        print(f"write to {FilePath}. ")
    # change_pace(FilePath, round(random.uniform(4.5, 5.5), 2)) # 不放缩配速
