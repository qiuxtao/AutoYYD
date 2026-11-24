import base64
import datetime
import random
import re
import time
import httpx
import json
import hashlib
import gzip
from typing import List, Dict, Optional
import pytz
from gmssl.sm4 import CryptSM4, SM4_ENCRYPT, SM4_DECRYPT
import gmssl.sm2 as sm2
from base64 import b64encode, b64decode
from gmssl import sm4, func
import traceback

MORNING_WINDOW = ("06:30", "07:50")
NIGHT_WINDOW = ("19:00", "20:30")
MORNING_TARGET_RUNS = 30
NIGHT_TARGET_RUNS = 30
TOTAL_TARGET_RUNS = 60
BEIJING_TIMEZONE = pytz.timezone("Asia/Shanghai")
RUN_START_FIELDS = ("recordStartTime", "startTime")
RUN_END_FIELDS = ("recordEndTime", "endTime")
RUN_QUALIFICATION_FIELDS = ("qualified", "isQualified", "qualifiedStatus")


class YunCore:
    def __init__(self, token, device_id, device_name, uuid, sign, utc, 
                 school_host, school_id, app_edition, md5key, platform,
                 public_key, private_key, cipherkey, cipherkeyencrypted,
                 run_config):
        self.my_token = token
        self.my_device_id = device_id
        self.my_device_name = device_name
        self.my_uuid = uuid
        self.my_sign = sign
        self.my_utc = utc
        self.my_host = school_host
        self.school_id = school_id
        self.my_app_edition = app_edition
        self.md5key = md5key
        self.platform = platform
        
        self.public_key_bytes = b64decode(public_key)
        self.private_key_bytes = b64decode(private_key)
        self.default_key = cipherkey
        self.CipherKeyEncrypted = cipherkeyencrypted
        
        # SM2 Crypt instance
        self.sm2_crypt = sm2.CryptSM2(
            public_key=self.bytes_to_hex(self.public_key_bytes[1:]), 
            private_key=self.bytes_to_hex(self.private_key_bytes), 
            mode=1, asn1=True
        )

        # Run configs
        self.strides = float(run_config.get("strides", 0.8))
        self.single_mileage_min_offset = float(run_config.get("single_mileage_min_offset", 0.5))
        self.single_mileage_max_offset = float(run_config.get("single_mileage_max_offset", -0.5))
        self.cadence_min_offset = int(run_config.get("cadence_min_offset", 30))
        self.cadence_max_offset = int(run_config.get("cadence_max_offset", -150))
        
        self.raType = None
        self.raId = None
        self.raRunArea = None
        self.raDislikes = None
        self.raCadenceMin = None
        self.raCadenceMax = None
        self.crsRunRecordId = None
        self.recordStartTime = None
        self.userName = None

    @staticmethod
    def string_to_hex(input_string):
        return hex(int.from_bytes(input_string.encode(), 'big'))[2:].upper()

    @staticmethod
    def bytes_to_hex(input_string):
        return hex(int.from_bytes(input_string, 'big'))[2:].upper()

    @staticmethod
    def encrypt_sm4(value, SM_KEY, isBytes=False):
        crypt_sm4 = CryptSM4()
        crypt_sm4.set_key(SM_KEY, SM4_ENCRYPT)
        if not isBytes:
            encrypt_value = b64encode(crypt_sm4.crypt_ecb(value.encode("utf-8")))
        else:
            encrypt_value = b64encode(crypt_sm4.crypt_ecb(value))
        return encrypt_value.decode()

    @staticmethod
    def decrypt_sm4(value, SM_KEY):
        crypt_sm4 = CryptSM4()
        crypt_sm4.set_key(SM_KEY, SM4_DECRYPT)
        decrypt_value = crypt_sm4.crypt_ecb(b64decode(value))
        return decrypt_value

    def encrypt_sm2(self, info):
        encode_info = self.sm2_crypt.encrypt(info.encode("utf-8"))
        encode_hex = encode_info.hex().upper()
        encode_hex_with_prefix = "04" + encode_hex # 添加04头
        encode_info = b64encode(bytes.fromhex(encode_hex_with_prefix)).decode()
        return encode_info

    def decrypt_sm2(self, info):
        decode_info = b64decode(info)
        decode_info = self.sm2_crypt.decrypt(decode_info)
        return decode_info

    @staticmethod
    def generate_sm4():
        key_hex = func.random_hex(32)
        key_bytes = bytes.fromhex(key_hex)
        return b64encode(key_bytes).decode('utf-8')

    def getsign(self, utc, uuid):
        sb = (
            "platform=" + self.platform + 
            "&utc=" + str(utc) + 
            "&uuid=" + str(uuid) + 
            "&appsecret=" + self.md5key
        )
        m = hashlib.md5()
        m.update(sb.encode("utf-8"))
        return m.hexdigest()

    @staticmethod
    async def get_global_schools(app_edition=None, cipherkey=None, cipherkeyencrypted=None, md5key=None):
        from core.version import get_latest_app_version
        resolved_version = app_edition or await get_latest_app_version()
        url = "https://sports.aiyyd.com:9011/api/app/lisshtcool"
        headers = {
            "version": resolved_version,
            "platform": "android",
            "isApp": "app",
            "Content-Type": "application/json",
            "User-Agent": "okhttp/3.12.0"
        }
        try:
            async with httpx.AsyncClient() as client:
                req = await client.post(url=url, content="", headers=headers, timeout=10)
            if req.status_code == 200:
                infojson = req.json()
                if isinstance(infojson, dict) and infojson.get('code') == 200:
                    return True, infojson.get('data', [])
            return False, f"Failed to get schools (HTTP {req.status_code})"
        except Exception as e:
            return False, str(e)

    async def default_post(
        self, router, data, headers=None, m_host=None, isBytes=False, gen_sign=True,
        *, require_http_success=False,
    ):
        m_host = m_host or self.my_host
        url = m_host + router
        
        my_utc = str(int(time.time())) if gen_sign else self.my_utc
        sign = self.getsign(my_utc, self.my_uuid) if gen_sign else self.my_sign
        
        if headers is None:
            headers = {
                'token': self.my_token,
                'isApp': 'app',
                'deviceId': self.my_device_id,
                'deviceName': self.my_device_name,
                'version': self.my_app_edition,
                'platform': 'android',
                'Content-Type': 'application/json; charset=utf-8',
                'Connection': 'Keep-Alive',
                'Accept-Encoding': 'gzip',
                'User-Agent': 'okhttp/4.9.1',
                'utc': my_utc,
                'uuid': self.my_uuid,
                'sign': sign
            }
            
        sm4_key = self.default_key if self.default_key and self.default_key.strip() else self.generate_sm4()
        
        data_json = {
            "cipherKey": self.encrypt_sm2(sm4_key),
            "content": self.encrypt_sm4(data, b64decode(sm4_key), isBytes=isBytes)
        }
        
        async with httpx.AsyncClient() as client:
            req = await client.post(url=url, content=json.dumps(data_json), headers=headers, timeout=15)
        if require_http_success:
            req.raise_for_status()
        try:
            return self.decrypt_sm4(req.text, b64decode(sm4_key)).decode()
        except:
            return req.text

    @staticmethod
    def _extract_minutes_of_day(time_str: Optional[str]) -> Optional[int]:
        """从任意日期时间字符串中提取 HH:MM 并转换为当日分钟数 [0, 1440)。"""
        if not time_str:
            return None
        s = str(time_str).strip()
        m = re.search(r'(?:^|\s|T)(\d{1,2}):(\d{2})(?::\d{2})?', s)
        if not m:
            return None
        hh = int(m.group(1))
        mm = int(m.group(2))
        if 0 <= hh < 24 and 0 <= mm < 60:
            return hh * 60 + mm
        return None

    @staticmethod
    def resolve_schedule_period(target_time: Optional[str], run_period: Optional[str] = "auto") -> str:
        """解析计划任务所属时段: 'morning' / 'night' / 'any'。"""
        explicit = (run_period or "auto").strip().lower()
        if explicit in ("morning", "night", "any"):
            return explicit
        mins = YunCore._extract_minutes_of_day(target_time)
        if mins is None:
            return "any"
        # 与学校规定窗口及控制台提示保持一致：06:30—07:50 归为晨跑，19:00—20:30 归为夜跑
        if 6 * 60 + 30 <= mins <= 7 * 60 + 50:
            return "morning"
        if 19 * 60 <= mins <= 20 * 60 + 30:
            return "night"
        return "any"

    @staticmethod
    def is_run_record_qualified(record: dict) -> bool:
        """判断云端单条跑步记录是否合格。"""
        return YunCore.record_qualification(record) == "qualified"

    @staticmethod
    def record_qualification(record: dict) -> str:
        """区分已确认合格、明确不合格和仍需确认的记录。"""
        if not isinstance(record, dict):
            return "pending"
        status = str(record.get("qualifiedStatus", "")).strip()
        qualified = status in ("1", "合格") or any(
            value is True or str(value).strip() == "1"
            for value in (record.get("qualified"), record.get("isQualified"))
        )
        if status == "不合格":
            return "pending" if qualified else "unqualified"
        return "qualified" if qualified else "pending"

    @staticmethod
    def run_record_id(record: dict) -> Optional[str]:
        if not isinstance(record, dict):
            return None
        value = record.get("id")
        if type(value) is int and value > 0:
            return str(value)
        if isinstance(value, str):
            value = value.strip()
            return value if value and value != "0" else None
        return None

    @staticmethod
    def beijing_record_date(value) -> Optional[datetime.date]:
        if not isinstance(value, str):
            return None
        value = value.strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T].+)?", value):
            return None
        try:
            timestamp = datetime.datetime.fromisoformat(value)
            if timestamp.tzinfo is not None:
                timestamp = timestamp.astimezone(BEIJING_TIMEZONE)
        except (ValueError, OverflowError):
            return None
        return timestamp.date()

    @staticmethod
    def _record_dates(record, fields):
        return {
            day for field in fields
            if (day := YunCore.beijing_record_date(record.get(field))) is not None
        }

    @staticmethod
    def daily_qualification(records: List[dict], business_date: datetime.date) -> str:
        """用云端实际开始日期判定当日额度，字段不明时暂缓。"""
        if not isinstance(records, list):
            return "pending"

        pending = False
        for record in records:
            if not isinstance(record, dict):
                pending = True
                continue
            qualification = YunCore.record_qualification(record)
            if qualification == "unqualified":
                continue

            start_dates = YunCore._record_dates(record, RUN_START_FIELDS)
            if len(start_dates) == 1:
                if business_date in start_dates:
                    if qualification == "qualified":
                        return "qualified"
                    pending = True
                continue

            # 缺少开始日期时，只有确定在当日前结束的记录可排除。
            end_dates = YunCore._record_dates(record, RUN_END_FIELDS)
            if start_dates or not end_dates or max(end_dates) >= business_date:
                pending = True

        return "pending" if pending else "clear"

    @staticmethod
    def daily_qualified_record_ids(records: List[dict], business_date: datetime.date) -> tuple[set[str], bool]:
        """返回已确认合格的当日记录 ID，及是否仍有无法确认的当日记录。"""
        if not isinstance(records, list):
            return set(), True

        qualified_ids = set()
        other_ids = set()
        pending = False
        for record in records:
            state = YunCore.daily_qualification([record], business_date)
            record_id = YunCore.run_record_id(record)
            if state == "pending" or (state == "qualified" and record_id is None):
                pending = True
            if record_id is None:
                continue
            if state == "qualified":
                qualified_ids.add(record_id)
            else:
                other_ids.add(record_id)

        conflicting_ids = qualified_ids & other_ids
        return qualified_ids - conflicting_ids, pending or bool(conflicting_ids)

    @staticmethod
    def classify_run_record_period(record: dict) -> str:
        """按开始/结束时间将云端跑步记录分类为 'morning' / 'night' / 'other'。"""
        if not isinstance(record, dict):
            return "other"
        for key in ("recordStartTime", "startTime", "recordEndTime", "endTime", "createTime", "recordTime", "recordDate"):
            mins = YunCore._extract_minutes_of_day(record.get(key))
            if mins is not None:
                # 晨跑窗口 06:30-07:50（含前后余量 05:30-09:00）
                if 5 * 60 + 30 <= mins <= 9 * 60:
                    return "morning"
                # 夜跑窗口 19:00-20:30（含前后余量 18:00-21:30）
                if 18 * 60 <= mins <= 21 * 60 + 30:
                    return "night"
                return "other"
        hint_text = " ".join(
            str(record.get(k) or "") for k in ("raName", "runName", "typeName", "periodName", "timePeriod", "raType")
        ).lower()
        if any(kw in hint_text for kw in ("晨", "早", "morning")):
            return "morning"
        if any(kw in hint_text for kw in ("夜", "晚", "night")):
            return "night"
        return "other"

    @staticmethod
    def summarize_term_runs(records: Optional[List[dict]]) -> dict:
        """按晨跑/夜跑规则统计当前学期跑次分布与有效进度。"""
        records = records if isinstance(records, list) else []
        raw_qualified = 0
        morning_qualified = 0
        night_qualified = 0
        other_qualified = 0

        for r in records:
            if not YunCore.is_run_record_qualified(r):
                continue
            raw_qualified += 1
            period = YunCore.classify_run_record_period(r)
            if period == "morning":
                morning_qualified += 1
            elif period == "night":
                night_qualified += 1
            else:
                other_qualified += 1

        effective_qualified = (
            min(morning_qualified, MORNING_TARGET_RUNS)
            + min(night_qualified, NIGHT_TARGET_RUNS)
            + other_qualified
        )
        return {
            "total_runs": len(records),
            "raw_qualified_runs": raw_qualified,
            "morning_qualified": morning_qualified,
            "night_qualified": night_qualified,
            "other_qualified": other_qualified,
            "effective_qualified": effective_qualified,
            "morning_target": MORNING_TARGET_RUNS,
            "night_target": NIGHT_TARGET_RUNS,
            "total_target": TOTAL_TARGET_RUNS,
        }

    @staticmethod
    def _select_cralist_entry(cralist: List[dict], expected_period: str = "any") -> dict:
        """当服务端下发多条跑步规则（如同时含晨跑/夜跑）时，匹配对应时段项。"""
        if not cralist:
            raise ValueError("cralist is empty")
        if len(cralist) == 1 or expected_period not in ("morning", "night"):
            return cralist[0]

        morning_kws = ("晨", "早", "morning")
        night_kws = ("夜", "晚", "night")
        target_kws = morning_kws if expected_period == "morning" else night_kws

        for item in cralist:
            if not isinstance(item, dict):
                continue
            text_parts = []
            for k, v in item.items():
                if k == "points":
                    continue
                if isinstance(v, (str, int, float)):
                    text_parts.append(str(v))
            joined = " ".join(text_parts).lower()
            if any(kw in joined for kw in target_kws):
                return item

        # 二级匹配：尝试检查 item 中的时间字段是否落在晨跑或夜跑区间
        for item in cralist:
            if not isinstance(item, dict):
                continue
            for k, v in item.items():
                if k == "points" or not isinstance(v, str):
                    continue
                mins = YunCore._extract_minutes_of_day(v)
                if mins is not None:
                    if expected_period == "morning" and (5 * 60 + 30 <= mins <= 9 * 60):
                        return item
                    if expected_period == "night" and (18 * 60 <= mins <= 21 * 60 + 30):
                        return item

        return cralist[0]

    async def init_run_info(self, expected_period: str = "any"):
        try:
            resp = await self.default_post("/run/getHomeRunInfo", "")
            data = json.loads(resp)
            if data.get('code') != 200:
                print(f"Error fetching home run info: {data}")
                return False, data.get('msg', 'Unknown Error')
                
            cralist = data['data']['cralist']
            if not cralist:
                return False, "No running task list available from server."
                
            run_data = self._select_cralist_entry(cralist, expected_period=expected_period)
            self.raType = run_data['raType']
            self.raId = run_data['id']
            self.school_id = run_data.get('schoolId', self.school_id)
            self.raRunArea = run_data['raRunArea']
            self.raDislikes = run_data['raDislikes']
            self.raCadenceMin = run_data['raCadenceMin'] + self.cadence_min_offset
            self.raCadenceMax = run_data['raCadenceMax'] + self.cadence_max_offset
            self.runFaceStatus = str(run_data.get('runFaceStatus', 'N') or 'N').strip().upper()
            return True, "Success"
        except Exception as e:
            traceback.print_exc()
            return False, str(e)

    async def start_run(self):
        data = {
            'raRunArea': self.raRunArea,
            'raType': self.raType,
            'raId': self.raId
        }
        resp = await self.default_post('/run/start', json.dumps(data))
        try:
            j = json.loads(resp)
        except Exception as e:
            return False, f"Failed to parse /run/start response: {resp}"

        if j.get('code') == 200:
            try:
                self.recordStartTime = j['data']['recordStartTime']
                self.crsRunRecordId = j['data']['id']
                self.userName = j['data']['studentId']
                self.randomList = j['data'].get('randomList') or []
                self.faceTime = j['data'].get('faceTime')
                return True, "云运动任务创建成功"
            except KeyError as e:
                return False, f"API returned 200 but missing field {e}. Full response: {j}"
        else:
            return False, f"API `/run/start` failed. Full response: {j}"

    async def compare_face(self, face_b64: str):
        """调用云运动人脸比对接口 /run/appFace/runFaceInfoComparison（APK 3.6.6 规范）。
        
        仅传递 faceBaseData 与 recordId，走通用加密拦截器，不进行额外 gzip。
        """
        data = {
            "faceBaseData": face_b64,
            "recordId": str(self.crsRunRecordId)
        }
        resp = await self.default_post("/run/appFace/runFaceInfoComparison", json.dumps(data), isBytes=False)
        try:
            j = json.loads(resp)
        except Exception as e:
            return False, f"人脸比对响应解析失败: {resp}", {}

        if j.get('code') != 200:
            return False, f"服务端业务错误: {j.get('msg', '未知错误')}", j

        data_obj = j.get('data') or {}
        status = data_obj.get('status')
        if status == 'Y':
            return True, "人脸比对核验成功", data_obj
        else:
            msg = data_obj.get('msg', 'status!=Y')
            return False, f"人脸核验未通过: {msg}", data_obj

    async def split_by_points_map(self, points, speed_pace):
        data = {
            "StepNumber": int(float(points[-1]['runMileage']) - float(points[0]['runMileage'])) / self.strides,
            'a': 0,
            'b': None,
            'c': None,
            "mileage": float(points[-1]['runMileage']) - float(points[0]['runMileage']),
            "orientationNum": 0,
            "runSteps": random.uniform(self.raCadenceMin, self.raCadenceMax),
            'cardPointList': points,
            "simulateNum": 0,
            "time": float(points[-1]['runTime']) - float(points[0]['runTime']),
            'crsRunRecordId': self.crsRunRecordId,
            "speeds": speed_pace,
            'schoolId': self.school_id,
            "strides": self.strides,
            'userName': self.userName
        }
        resp = await self.default_post("/run/splitPointCheating", gzip.compress(data=json.dumps(data).encode("utf-8")), isBytes=True)
        return resp

    async def finish_by_points_map(self, task_map):
        data = {
            'recordMileage': task_map['data']['recordMileage'],
            'recodeCadence': task_map['data']['recodeCadence'],
            'recodePace': task_map['data']['recodePace'],
            'deviceName': self.my_device_name,
            'sysEdition': "14", # Fallback
            'appEdition': self.my_app_edition,
            'raIsStartPoint': 'Y',
            'raIsEndPoint': 'Y',
            'raRunArea': self.raRunArea,
            'recodeDislikes': str(task_map['data']['recodeDislikes']),
            'raId': str(self.raId),
            'raType': self.raType,
            'id': str(self.crsRunRecordId),
            'duration': task_map['data']['duration'],
            'recordStartTime': self.recordStartTime,
            'manageList': task_map['data']['manageList'],
            'remake': '1'
        }
        resp = await self.default_post("/run/finish", json.dumps(data))
        return resp

    async def get_terms(self):
        try:
            resp = await self.default_post("/run/listXnYearXqByStudentId", "", require_http_success=True)
            try:
                term_list = json.loads(resp)
            except:
                return False, f"List terms failed: {resp[:200]}"
                
            if term_list.get("code") != 200:
                return False, term_list.get("msg", "获取学期失败")
                
            terms = term_list.get("data", [])
            if not terms:
                return False, "没有任何学期数据"
                
            filtered_terms = []
            for term in terms:
                # 只保留 2025-2026 及以后的学期
                try:
                    year = int(term['key'][:4])
                    if year >= 2025:
                        filtered_terms.append(term)
                except Exception:
                    filtered_terms.append(term)

            # 严格按时间倒序（最新学期排在最前）进行排序
            import re
            def get_term_order_key(t):
                sjd = t.get('sjd', '')
                if sjd and '-' in sjd:
                    start_date = sjd.split('-')[0].strip()
                    if len(start_date) >= 8:
                        return start_date
                key = t.get('key', '')
                xn_year = t.get('xnYear', '')
                m_year = re.search(r'(\d{4})', xn_year or key)
                year = int(m_year.group(1)) if m_year else 2000
                xq_val = str(t.get('xq', ''))
                term_num = 2 if ('2' in xq_val or '二' in key) else 1
                return f"{year:04d}_{term_num}"

            filtered_terms.sort(key=get_term_order_key, reverse=True)
            return True, filtered_terms
        except Exception as e:
            import traceback
            traceback.print_exc()
            return False, str(e)

    @staticmethod
    def get_current_term_info(terms):
        """根据当前日期智能识别当前学期（基于 sjd 时间区间如 2026.09.01-2027.01.31）"""
        if not terms:
            return None
        import datetime
        today_str = datetime.date.today().strftime("%Y.%m.%d")
        for t in terms:
            sjd = t.get('sjd', '')
            if '-' in sjd:
                parts = sjd.split('-')
                if len(parts) == 2:
                    start, end = parts[0].strip(), parts[1].strip()
                    if start <= today_str <= end:
                        return t
        return terms[0]

    async def get_term_history(self, term_value):
        try:
            run_list_resp = await self.default_post(
                "/run/crsReocordInfoList", json.dumps({"tableName": term_value}), require_http_success=True,
            )
            run_list = json.loads(run_list_resp)
        except Exception as e:
            return False, str(e)

        if not isinstance(run_list, dict):
            return False, "云端跑步记录响应格式无效"
        if run_list.get("code") != 200:
            return False, str(run_list.get("msg") or "获取云端跑步记录失败")
        payload = run_list.get("data")
        months = payload.get("rank") if isinstance(payload, dict) else None
        if not isinstance(months, list):
            return False, "云端跑步记录缺少有效的月份列表"

        runs = []
        for month in months:
            records = month.get("rankList") if isinstance(month, dict) else None
            if not isinstance(records, list) or not all(isinstance(run, dict) for run in records):
                return False, "云端跑步记录列表格式无效"
            runs.extend(dict(run, month_label=month.get("month", "")) for run in records)
        return True, runs

    @staticmethod
    def find_automatic_term(terms, business_date: datetime.date) -> Optional[dict]:
        """只选日期范围明确且唯一覆盖业务日的云端学期。"""
        if not isinstance(terms, list):
            return None

        covering_terms = {}
        for term in terms:
            if not isinstance(term, dict):
                continue
            dates = term.get("sjd")
            if not isinstance(dates, str):
                continue
            match = re.fullmatch(
                r"\s*(\d{4}[.-]\d{1,2}[.-]\d{1,2})\s*-\s*(\d{4}[.-]\d{1,2}[.-]\d{1,2})\s*",
                dates,
            )
            if not match:
                continue
            try:
                start, end = [
                    datetime.datetime.strptime(value.replace(".", "-"), "%Y-%m-%d").date()
                    for value in match.groups()
                ]
            except ValueError:
                continue
            if start <= business_date <= end:
                value = term.get("value")
                if not isinstance(value, str) or not value.strip():
                    return None
                covering_terms[value.strip()] = term

        if len(covering_terms) != 1:
            return None
        return next(iter(covering_terms.values()))

    async def get_automatic_run_history(self, business_date: datetime.date, *, terms=None):
        """查有效学期历史，尝试补查可能影响当日额度的未确认记录。"""
        if terms is None:
            success, terms = await self.get_terms()
            if not success:
                return False, terms
        term = YunCore.find_automatic_term(terms, business_date)
        if term is None:
            return False, "无法唯一确认覆盖业务日期的云端学期"
        term_value = term["value"].strip()
        success, records = await self.get_term_history(term_value)
        if not success:
            return False, records

        for index, record in enumerate(records):
            record_id = YunCore.run_record_id(record)
            if record_id is None or YunCore.daily_qualification([record], business_date) != "pending":
                continue
            date_hints = YunCore._record_dates(record, RUN_START_FIELDS + RUN_END_FIELDS + ("recordDate",))
            if business_date not in date_hints:
                continue

            success, response = await self.get_run_detail(record_id, term_value)
            if not success or not isinstance(response, dict) or response.get("code") != 200:
                continue
            detail = response.get("data")
            if not isinstance(detail, dict) or ("id" in detail and YunCore.run_record_id(detail) != record_id):
                continue
            if any(
                len(YunCore._record_dates(record, fields) | YunCore._record_dates(detail, fields)) > 1
                for fields in (RUN_START_FIELDS, RUN_END_FIELDS)
            ):
                continue

            qualification = YunCore.record_qualification(record)
            detail_qualification = YunCore.record_qualification(detail)
            if qualification == "qualified" and detail_qualification == "unqualified":
                continue
            enriched = record.copy()
            for field in RUN_START_FIELDS + RUN_END_FIELDS:
                if YunCore.beijing_record_date(detail.get(field)) is not None:
                    enriched[field] = detail[field]
            if detail_qualification != "pending":
                for field in RUN_QUALIFICATION_FIELDS:
                    enriched.pop(field, None)
                    if field in detail:
                        enriched[field] = detail[field]
            records[index] = enriched

        return True, records

    async def get_run_detail(self, run_id, table_name):
        try:
            payload = json.dumps({"id": run_id, "tableName": table_name})
            
            my_utc = str(int(time.time()))
            headers = {
                'token': self.my_token,
                'isApp': 'app',
                'deviceId': self.my_device_id,
                'deviceName': self.my_device_name,
                'version': self.my_app_edition,
                'platform': 'android',
                'Content-Type': 'application/json; charset=utf-8',
                'Connection': 'Keep-Alive',
                'Accept-Encoding': 'gzip',
                'User-Agent': 'okhttp/4.9.1',
                'utc': my_utc,
                'uuid': self.my_uuid,
                'sign': self.getsign(my_utc, self.my_uuid)
            }
            
            sm4_key = self.generate_sm4()
            data_json = {
                "cipherKey": self.encrypt_sm2(sm4_key),
                "content": self.encrypt_sm4(payload, b64decode(sm4_key), isBytes=False)
            }
            
            url = self.my_host + "/run/crsReocordInfo"
            async with httpx.AsyncClient() as client:
                req = await client.post(url=url, content=json.dumps(data_json), headers=headers, timeout=15)
            req.raise_for_status()
            
            import gzip
            decrypted_bytes = self.decrypt_sm4(req.text, b64decode(sm4_key))
            text = gzip.decompress(decrypted_bytes).decode('utf-8')
            
            return True, json.loads(text)
        except Exception as e:
            return False, str(e)
