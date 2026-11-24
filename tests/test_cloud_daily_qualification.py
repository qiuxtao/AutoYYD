import asyncio
import datetime
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from core.yun import YunCore


BUSINESS_DATE = datetime.date(2026, 11, 24)


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        ({"qualified": True}, "qualified"),
        ({"isQualified": "1"}, "qualified"),
        ({"qualifiedStatus": "合格"}, "qualified"),
        ({"qualifiedStatus": "不合格"}, "unqualified"),
        ({"qualified": 0, "isQualified": False}, "pending"),
        ({"qualifiedStatus": "未合格"}, "pending"),
        ({"qualifiedStatus": "不合格", "qualified": 1}, "pending"),
        ({}, "pending"),
    ],
)
def test_record_qualification_distinguishes_terminal_and_unknown(record, expected):
    assert YunCore.record_qualification(record) == expected


@pytest.mark.parametrize(
    ("records", "expected"),
    [
        ([], "clear"),
        (None, "pending"),
        ([{"startTime": "2026-11-23T16:15:00Z", "qualified": 1}], "qualified"),
        ([{"startTime": "2026-11-24 06:31:00", "qualifiedStatus": "不合格"}], "clear"),
        ([{"startTime": "2026-11-24 06:31:00", "qualified": 0}], "pending"),
        (
            [{"startTime": "2026-11-23 23:59:00", "recordEndTime": "2026-11-24 00:15:00", "qualified": 1}],
            "clear",
        ),
        ([{"recordEndTime": "2026-11-24 07:10:00", "qualified": 1}], "pending"),
        ([{"recordEndTime": "2026-11-23 07:10:00", "qualified": 1}], "clear"),
        ([{"recordDate": "2026-11-23", "qualified": 1}], "pending"),
        (
            [{"recordStartTime": "2026-11-23 07:10:00", "startTime": "2026-11-24 07:10:00", "qualified": 1}],
            "pending",
        ),
        ([{}, {"startTime": "2026-11-24 06:31:00", "qualified": 1}], "qualified"),
    ],
)
def test_daily_qualification_uses_beijing_start_date(records, expected):
    assert YunCore.daily_qualification(records, BUSINESS_DATE) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(182, "182"), (" 182 ", "182"), (True, None), ("", None), (None, None)],
)
def test_run_record_id_is_normalized(value, expected):
    assert YunCore.run_record_id({"id": value}) == expected


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ({"code": 200, "data": {"rank": []}}, (True, [])),
        (
            {"code": 200, "data": {"rank": [{"month": "11月", "rankList": [{"id": 182}]}]}},
            (True, [{"id": 182, "month_label": "11月"}]),
        ),
        ({"code": 403, "msg": "会话失效"}, (False, "会话失效")),
        ({"code": 200, "data": {}}, (False, "云端跑步记录缺少有效的月份列表")),
        ({"code": 200, "data": {"rank": [{"rankList": [None]}]}}, (False, "云端跑步记录列表格式无效")),
        ([], (False, "云端跑步记录响应格式无效")),
    ],
)
def test_term_history_checks_response_and_nested_record_list(response, expected):
    core = YunCore.__new__(YunCore)
    core.default_post = AsyncMock(return_value=json.dumps(response))

    assert asyncio.run(core.get_term_history("2026-Fall")) == expected


def test_term_history_rejects_failed_http_response_with_successful_json(monkeypatch):
    core = YunCore(
        "token", "", "", "", "", "", "https://school.invalid", "", "", "", "", "", "", "", "", {},
    )
    monkeypatch.setattr(core, "encrypt_sm2", lambda _key: "")
    monkeypatch.setattr(core, "encrypt_sm4", lambda *args, **kwargs: "")

    client = AsyncMock()
    client.__aenter__.return_value = client
    client.post.return_value = httpx.Response(
        503,
        json={"code": 200, "data": {"rank": []}},
        request=httpx.Request("POST", "https://school.invalid/run/crsReocordInfoList"),
    )
    monkeypatch.setattr(httpx, "AsyncClient", lambda: client)

    success, message = asyncio.run(core.get_term_history("current"))

    assert not success
    assert "503" in message


def test_automatic_history_queries_only_matching_term():
    core = YunCore.__new__(YunCore)
    core.get_terms = AsyncMock(return_value=(True, [
        {"value": "future", "sjd": "2027.02.01-2027.07.15"},
        {"value": "current", "sjd": "2026-09-01 - 2026-11-24"},
        {"value": "past", "sjd": "2026.02.01-2026.07.15"},
    ]))
    core.get_term_history = AsyncMock(return_value=(True, []))

    assert asyncio.run(core.get_automatic_run_history(BUSINESS_DATE)) == (True, [])
    core.get_term_history.assert_awaited_once_with("current")


@pytest.mark.parametrize(
    "terms",
    [
        [{"value": "fallback"}],
        [{"value": "past", "sjd": "2026.02.01-2026.07.15"}],
        [{"value": "invalid", "sjd": "2026.02.31-2026.12.31"}],
        [{"sjd": "2026.09.01-2027.01.31"}],
        [
            {"value": "one", "sjd": "2026.09.01-2027.01.31"},
            {"value": "two", "sjd": "2026.09.01-2027.01.31"},
        ],
    ],
)
def test_automatic_history_rejects_unknown_or_ambiguous_terms(terms):
    core = YunCore.__new__(YunCore)
    core.get_terms = AsyncMock(return_value=(True, terms))
    core.get_term_history = AsyncMock()

    success, message = asyncio.run(core.get_automatic_run_history(BUSINESS_DATE))

    assert not success
    assert message
    core.get_term_history.assert_not_awaited()


def test_automatic_history_enriches_current_day_records_only():
    core = YunCore.__new__(YunCore)
    core.get_terms = AsyncMock(return_value=(True, [
        {"value": "current", "sjd": "2026.09.01-2027.01.31"},
    ]))
    core.get_term_history = AsyncMock(return_value=(True, [
        {"id": 10, "recordEndTime": "2026-11-23 07:45:00", "qualified": 1},
        {"id": 20, "recordEndTime": "2026-11-24 07:45:00", "qualified": 1},
        {"id": 30, "recordStartTime": "2026-11-24 07:00:00", "qualified": 0},
        {"id": 40},
    ]))
    core.get_run_detail = AsyncMock(side_effect=[
        (True, {"code": 200, "data": {"id": 20, "recordStartTime": "2026-11-24 07:00:00"}}),
        (True, {"code": 200, "data": {"id": 30, "qualifiedStatus": "不合格"}}),
    ])

    success, records = asyncio.run(core.get_automatic_run_history(BUSINESS_DATE))

    assert success
    assert [call.args for call in core.get_run_detail.await_args_list] == [("20", "current"), ("30", "current")]
    assert YunCore.daily_qualification(records, BUSINESS_DATE) == "qualified"
    assert YunCore.record_qualification(records[2]) == "unqualified"


@pytest.mark.parametrize(
    "detail",
    [
        (False, "查询失败"),
        (True, {"code": 403, "data": {"qualifiedStatus": "不合格"}}),
        (True, {"code": 200, "data": {"id": 50, "qualifiedStatus": "不合格"}}),
        (True, {"code": 200, "data": {"id": None, "qualifiedStatus": "不合格"}}),
        (True, {"code": 200, "data": {"recordStartTime": "2026-11-23 07:00:00", "qualified": 1}}),
        (True, {"code": 200, "data": {"recordEndTime": "2026-11-23 07:45:00", "qualified": 1}}),
        (True, {"code": 200, "data": {"qualified": 0}}),
    ],
)
def test_automatic_history_leaves_unverified_detail_pending(detail):
    core = YunCore.__new__(YunCore)
    core.get_terms = AsyncMock(return_value=(True, [
        {"value": "current", "sjd": "2026.09.01-2027.01.31"},
    ]))
    core.get_term_history = AsyncMock(return_value=(True, [
        {"id": 30, "recordStartTime": "2026-11-24 07:00:00", "recordEndTime": "2026-11-24 07:45:00"},
    ]))
    core.get_run_detail = AsyncMock(return_value=detail)

    success, records = asyncio.run(core.get_automatic_run_history(BUSINESS_DATE))

    assert success
    assert YunCore.daily_qualification(records, BUSINESS_DATE) == "pending"
