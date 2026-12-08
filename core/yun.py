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

from core.http_client import (
    build_yun_headers,
    format_http_error_detail,
    make_session_key,
    yun_async_client,
)

BEIJING_TIMEZONE = pytz.timezone("Asia/Shanghai")
RUN_START_FIELDS = ("recordStartTime", "startTime")
RUN_END_FIELDS = ("recordEndTime", "endTime")
RUN_QUALIFICATION_FIELDS = ("qualified", "isQualified", "qualifiedStatus")


class YunCore:
    def __init__(self, token, device_id, device_name, uuid, sign, utc, 
                 school_host, school_id, app_edition, md5key, platform,
                 public_key, private_key, cipherkey, cipherkeyencrypted,
                 run_config, sys_edition=""):
        self.my_token = token
        self.my_device_id = device_id
        self.my_device_name = device_name
        self.my_uuid = uuid
        self.my_sign = sign
        self.my_utc = utc
        self.my_host = school_host
        self.school_id = school_id
        self.my_app_edition = app_edition
        self.my_sys_edition = str(sys_edition or "")
        self.md5key = md5key
        self.platform = platform
        self.last_http_status = None
        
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

    def _session_key(self):
        return make_session_key(self.my_host, self.school_id, self.my_device_id or self.my_uuid)

    def _build_headers(self, utc: str, sign: str) -> dict[str, str]:
        return build_yun_headers(
            token=self.my_token,
            device_id=self.my_device_id or self.my_uuid,
            device_name=self.my_device_name,
            version=self.my_app_edition,
            sys_version=getattr(self, "my_sys_edition", ""),
            platform=self.platform,
            uuid=self.my_uuid,
            utc=str(utc),
            sign=sign,
        )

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
        }
        try:
            session_key = make_session_key("https://sports.aiyyd.com:9011", "global", "schools")
            async with yun_async_client(session_key) as client:
                req = await client.post(url=url, content="", headers=headers, timeout=10)
            if req.status_code == 200:
                infojson = req.json()
                if isinstance(infojson, dict) and infojson.get('code') == 200:
                    return True, infojson.get('data', [])
            return False, f"Failed to get schools ({format_http_error_detail(req.status_code, req.text, url)})"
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
            headers = self._build_headers(my_utc, sign)
            
        sm4_key = self.default_key if self.default_key and self.default_key.strip() else self.generate_sm4()
        
        data_json = {
            "cipherKey": self.encrypt_sm2(sm4_key),
            "content": self.encrypt_sm4(data, b64decode(sm4_key), isBytes=isBytes)
        }
        
        async with yun_async_client(self._session_key()) as client:
            req = await client.post(url=url, content=json.dumps(data_json), headers=headers, timeout=15)
        self.last_http_status = req.status_code
        if require_http_success:
            req.raise_for_status()
        try:
            return self.decrypt_sm4(req.text, b64decode(sm4_key)).decode()
        except:
            return req.text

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
    def _nonnegative_run_count(value) -> int | None:
        if isinstance(value, str):
            value = value.strip()
            if len(value) > 16 or re.fullmatch(r"[0-9]+", value) is None:
                return None
            value = int(value)
        return value if type(value) is int and 0 <= value <= 2**53 - 1 else None

    @staticmethod
    def record_effective_runs(record: dict) -> int | None:
        """读取单条记录计入的有效次数，缺少判定字段时返回 None。"""
        if not isinstance(record, dict):
            return None
        if "effectiveNum" not in record:
            return 0 if YunCore.record_qualification(record) == "unqualified" else None
        value = record["effectiveNum"]
        return 0 if value is None else YunCore._nonnegative_run_count(value)

    @staticmethod
    def effective_term_records(
        records: Optional[List[dict]], *, official_total: int | None = None,
    ) -> list[tuple[dict, int]] | None:
        """按云端记录 ID 去重，用已核实的总数判断是否还有漏计次数。"""
        if not isinstance(records, list):
            return None
        seen = {}
        result = []
        for record in records:
            count = YunCore.record_effective_runs(record)
            if count is None and (not isinstance(record, dict) or "effectiveNum" in record):
                return None
            record_id = YunCore.run_record_id(record)
            if record_id in seen:
                index = seen[record_id]
                previous_count = result[index][1]
                if previous_count is None:
                    result[index] = (record, count)
                elif count is not None and previous_count != count:
                    return None
                continue
            if record_id is not None:
                seen[record_id] = len(result)
            result.append((record, count))

        if any(count is None for _, count in result):
            known_total = sum(count for _, count in result if count is not None)
            if known_total != official_total:
                return None
        return [(record, count or 0) for record, count in result]

    @staticmethod
    def summarize_term_runs(records: Optional[List[dict]]) -> dict:
        """统计云端学期记录总数、合格记录数和计入的有效次数。"""
        effective_records = YunCore.effective_term_records(records)
        records = records if isinstance(records, list) else []
        return {
            "total_runs": len(records),
            "raw_qualified_runs": sum(YunCore.is_run_record_qualified(record) for record in records),
            "effective_runs": sum(count for _, count in effective_records) if effective_records is not None else None,
        }

    async def get_current_effective_runs(self) -> int | None:
        """读取官方首页显示的当前有效次数。"""
        try:
            response = await self.default_post("/run/getHomeRunInfo", "", require_http_success=True)
            payload = json.loads(response)
        except httpx.HTTPStatusError as exc:
            import logging
            logging.getLogger(__name__).warning(
                "读取官方有效次数失败: %s",
                format_http_error_detail(exc.response.status_code, exc.response.text, str(exc.request.url)),
            )
            return None
        except (httpx.HTTPError, ValueError, TypeError):
            return None
        data = payload.get("data") if isinstance(payload, dict) and payload.get("code") == 200 else None
        return self._nonnegative_run_count(data.get("qualifiedCount")) if isinstance(data, dict) else None

    async def init_run_info(self):
        try:
            resp = await self.default_post("/run/getHomeRunInfo", "")
            try:
                data = json.loads(resp)
            except Exception:
                status = getattr(self, "last_http_status", None)
                if status not in (None, 200):
                    return False, format_http_error_detail(status, resp)
                raise
            if data.get('code') != 200:
                print(f"Error fetching home run info: {data}")
                return False, data.get('msg', 'Unknown Error')
                
            cralist = data['data']['cralist']
            if not cralist:
                return False, "No running task list available from server."
                
            run_data = cralist[0]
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
            status = getattr(self, "last_http_status", None)
            if status not in (None, 200):
                return False, format_http_error_detail(status, resp)
            return False, f"Failed to parse /run/start response: {resp[:200]}"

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
        except httpx.HTTPStatusError as exc:
            return False, format_http_error_detail(exc.response.status_code, exc.response.text, str(exc.request.url))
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
        except httpx.HTTPStatusError as exc:
            return False, format_http_error_detail(exc.response.status_code, exc.response.text, str(exc.request.url))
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
            headers = self._build_headers(my_utc, self.getsign(my_utc, self.my_uuid))
            
            sm4_key = self.generate_sm4()
            data_json = {
                "cipherKey": self.encrypt_sm2(sm4_key),
                "content": self.encrypt_sm4(payload, b64decode(sm4_key), isBytes=False)
            }
            
            url = self.my_host + "/run/crsReocordInfo"
            async with yun_async_client(self._session_key()) as client:
                req = await client.post(url=url, content=json.dumps(data_json), headers=headers, timeout=15)
            req.raise_for_status()
            
            import gzip
            decrypted_bytes = self.decrypt_sm4(req.text, b64decode(sm4_key))
            text = gzip.decompress(decrypted_bytes).decode('utf-8')
            
            return True, json.loads(text)
        except httpx.HTTPStatusError as exc:
            return False, format_http_error_detail(exc.response.status_code, exc.response.text, str(exc.request.url))
        except Exception as e:
            return False, str(e)
