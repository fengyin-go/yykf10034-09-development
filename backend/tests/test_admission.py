"""入口核验与票额发布场景测试。

覆盖需求里的完整流程：
  1. 票务发布已发行票额后，安保才能按票额生成入口核验回执；
  2. 东门开放一批 5 张票，一张办完入场，另一张扫码到一半时票务撤回；
  3. 撤回读取实际核验：已入场回执保留、未完成的扫码作废、未使用票一并作废；
  4. 同一提交标识断线重复提交，只记一次入场；
  5. 跨区域提交（东门票在西门）被拦截，不能形成入场；
  6. 换岗后重新进入安保和票务，仍可追溯已入场那一票所属批次。
"""
from __future__ import annotations

import json

import pytest

from app.services import service_for
from app.services.admission import (
    STATUS_ADMITTED,
    STATUS_BLOCKED,
    STATUS_PENDING,
    STATUS_VOIDED,
    batch_summary,
    list_verifications,
    security_summary,
    submit_verification,
)
from app.services.ticket import TicketService
from app.store import store

EAST_SECURITY = 10
WEST_SECURITY = 11
BATCH_ID = 10  # seed 里的东门专场票，发行 5 张


def _ticket_service() -> TicketService:
    service = service_for("ticket")
    assert isinstance(service, TicketService)
    return service


def _security_service():
    service = service_for("security")
    assert service is not None
    return service


@pytest.fixture()
def east_batch():
    """重置东门批次和两个入口岗，保证每个用例从干净状态开始。"""
    verification = store.rows("entry_verification")
    verification.clear()
    ticket = store.find("ticket", BATCH_ID)
    assert ticket is not None
    ticket.update({
        "status": "待核对", "pending": True, "abnormal": False,
        "发行数量": 5, "售出数量": 5, "剩余数量": 5,
        "批次编号": "BATCH-0010", "入场入口": "东门", "发布票额": 0,
        "已入场数量": 0, "最近核验回执": "", "入场核验记录": "[]",
        "撤回时间": "", "撤回原因": "", "撤回结果": "", "撤回核验快照": "",
    })
    for security_id, gate in ((EAST_SECURITY, "东门"), (WEST_SECURITY, "西门")):
        security = store.find("security", security_id)
        assert security is not None
        security.update({
            "status": "已布防", "入场入口": gate,
            "入场核验数量": 0, "最近核验回执": "", "入场核验记录": "[]",
        })
    yield
    verification.clear()


def _verify(ticket_no: str, gate: str, security_id: int, request_id: str, stage: str = "confirm"):
    return submit_verification(
        ticket_no=ticket_no,
        gate=gate,
        request_id=request_id,
        security_id=security_id,
        batch_id=BATCH_ID,
        stage=stage,
    )


def test_entry_requires_published_quota(east_batch):
    """未发布票额前，入口岗不能生成回执。"""
    ticket_service = _ticket_service()
    ticket = store.find("ticket", BATCH_ID)
    assert ticket["status"] == "待核对"

    record, message, detail = _verify("BATCH-0010-0001", "东门", EAST_SECURITY, "req-before-publish")
    assert record is not None
    assert record["status"] == STATUS_BLOCKED
    assert detail["ok"] is False
    assert "未发布" in message or "尚未发布" in message

    entry, message = ticket_service.run_action(BATCH_ID, "发布票额", "东门")
    assert entry is not None
    assert entry["status"] == "已发布"
    assert int(entry["发布票额"]) == 5
    assert entry["入场入口"] == "东门"

    published = detail_records = list_verifications(batch_id=BATCH_ID)
    assert all(r["status"] == STATUS_BLOCKED for r in published)
    assert detail_records

    record, message, detail = _verify("BATCH-0010-0001", "东门", EAST_SECURITY, "req-after-publish")
    assert record is not None
    assert record["status"] == STATUS_ADMITTED
    assert detail["receipt"] is not None
    assert detail["receipt"]["批次编号"] == "BATCH-0010"
    assert detail["receipt"]["发布票额"] == 5


def test_east_batch_one_admitted_one_mid_scan_then_revoke(east_batch):
    """东门 5 张：一张入场、一张扫码中时撤回，撤回读取实际核验。"""
    ticket_service = _ticket_service()
    ticket_service.run_action(BATCH_ID, "发布票额", "东门")

    admitted, message, detail = _verify("BATCH-0010-0001", "东门", EAST_SECURITY, "req-admit-1")
    assert admitted["status"] == STATUS_ADMITTED
    receipt_no = detail["receipt"]["回执编号"]
    assert receipt_no
    assert detail["summary"]["admitted_count"] == 1
    assert detail["summary"]["remaining"] == 4

    scanning, message, detail = _verify(
        "BATCH-0010-0002", "东门", EAST_SECURITY, "req-scan-2", stage="scan")
    assert scanning["status"] == STATUS_PENDING
    assert detail["receipt"] is None
    assert detail["summary"]["admitted_count"] == 1

    entry, message = ticket_service.run_action(BATCH_ID, "撤回批次", "活动取消，撤回东门批次")
    assert entry is not None
    assert entry["status"] == "已撤回"
    assert int(entry["已入场数量"]) == 1
    assert int(entry["撤回数量"]) == 4
    assert "1 张已完成入场" in message and "4 张未使用票作废" in message

    summary = batch_summary(BATCH_ID)
    assert summary["revoked"] is True
    assert summary["admitted_count"] == 1
    assert summary["unused_count"] == 4
    assert summary["pending_count"] == 0
    # 已入场回执保留，扫码中的记录被作废。
    assert [r["回执编号"] for r in summary["verifications"] if r["status"] == STATUS_ADMITTED] == [receipt_no]
    voided = [r for r in summary["verifications"] if r["status"] == STATUS_VOIDED]
    assert len(voided) == 1
    assert voided[0]["票号"] == "BATCH-0010-0002"

    # 扫码到一半的那一张，之后确认也得到与票务撤回一致的结论。
    from app.services.admission import confirm_verification
    record, message, detail = confirm_verification(scanning["id"])
    assert record["status"] == STATUS_VOIDED
    assert "撤回" in message

    # 撤回后其余未使用票也不能再入场。
    later, message, detail = _verify("BATCH-0010-0003", "东门", EAST_SECURITY, "req-after-revoke")
    assert later["status"] == STATUS_VOIDED
    assert detail["ok"] is False


def test_duplicate_submission_after_disconnect_counts_once(east_batch):
    """断线后同一提交标识重复提交，只记一次入场。"""
    _ticket_service().run_action(BATCH_ID, "发布票额", "东门")

    first, message, detail = _verify("BATCH-0010-0001", "东门", EAST_SECURITY, "req-retry-1")
    assert first["status"] == STATUS_ADMITTED
    first_receipt = detail["receipt"]["回执编号"]

    for _ in range(3):
        again, message, detail = _verify(
            "BATCH-0010-0001", "东门", EAST_SECURITY, "req-retry-1")
        assert again["id"] == first["id"]
        assert detail["idempotent"] is True
        assert detail["receipt"]["回执编号"] == first_receipt

    summary = batch_summary(BATCH_ID)
    assert summary["admitted_count"] == 1
    assert len([r for r in summary["verifications"] if r["status"] == STATUS_ADMITTED]) == 1
    admitted_records = list_verifications(batch_id=BATCH_ID, status=STATUS_ADMITTED)
    assert len(admitted_records) == 1

    # 同一票号换一个提交标识重复核验，也返回原回执，不重复记录。
    other, message, detail = _verify("BATCH-0010-0001", "东门", EAST_SECURITY, "req-retry-new")
    assert detail["idempotent"] is True
    assert detail["receipt"]["回执编号"] == first_receipt
    assert batch_summary(BATCH_ID)["admitted_count"] == 1


def test_cross_region_submission_blocked(east_batch):
    """东门票不能在西门形成入场。"""
    _ticket_service().run_action(BATCH_ID, "发布票额", "东门")

    record, message, detail = _verify("BATCH-0010-0001", "西门", WEST_SECURITY, "req-west-1")
    assert record["status"] == STATUS_BLOCKED
    assert detail["ok"] is False
    assert "跨区域" in message
    assert detail["summary"]["admitted_count"] == 0
    assert detail["receipt"] is None

    # 扫码阶段同样拦截。
    scan, message, detail = _verify(
        "BATCH-0010-0002", "西门", WEST_SECURITY, "req-west-2", stage="scan")
    assert scan["status"] == STATUS_BLOCKED
    assert detail["ok"] is False

    # 东门仍然可以正常入场，西门拦截不占票额。
    ok, message, detail = _verify("BATCH-0010-0001", "东门", EAST_SECURITY, "req-east-1")
    assert ok["status"] == STATUS_ADMITTED


def test_traceability_after_shift_change(east_batch):
    """换岗后重新进入安保和票务，仍可追溯已入场那一票所属批次。"""
    ticket_service = _ticket_service()
    ticket_service.run_action(BATCH_ID, "发布票额", "东门")
    record, message, detail = _verify("BATCH-0010-0001", "东门", EAST_SECURITY, "req-trace-1")
    receipt_no = detail["receipt"]["回执编号"]

    # 模拟换岗：重新从仓库读取票务单和安保单（不依赖内存里的局部变量）。
    reopened_ticket = store.find("ticket", BATCH_ID)
    assert reopened_ticket is not None
    trace = json.loads(reopened_ticket["入场核验记录"])
    assert len(trace) == 1
    assert trace[0]["回执编号"] == receipt_no
    assert trace[0]["批次编号"] == "BATCH-0010"
    assert trace[0]["票号"] == "BATCH-0010-0001"
    assert reopened_ticket["最近核验回执"] == receipt_no
    assert int(reopened_ticket["已入场数量"]) == 1

    reopened_security = store.find("security", EAST_SECURITY)
    assert reopened_security is not None
    assert reopened_security["最近核验回执"] == receipt_no
    security_trace = json.loads(reopened_security["入场核验记录"])
    assert security_trace[0]["批次快照"]
    snapshot = json.loads(security_trace[0]["批次快照"])
    assert snapshot["批次编号"] == "BATCH-0010"
    assert snapshot["入场入口"] == "东门"

    # 票务单返回的摘要也能串起批次和回执。
    summary = batch_summary(BATCH_ID)
    receipt = [r for r in summary["verifications"] if r["status"] == STATUS_ADMITTED][0]
    assert receipt["回执编号"] == receipt_no
    assert receipt["批次ID"] == BATCH_ID

    # 安保侧查询同样能拿到回执明细。
    sec_summary = security_summary(EAST_SECURITY)
    assert sec_summary["receipts"][0]["回执编号"] == receipt_no
    assert sec_summary["receipts"][0]["票号"] == "BATCH-0010-0001"


def test_ticket_quota_exhaustion_and_range(east_batch):
    """超出已发布票额范围的票号和用完票额都不能入场。"""
    _ticket_service().run_action(BATCH_ID, "发布票额", "东门")

    out_of_range, message, detail = _verify("BATCH-0010-0006", "东门", EAST_SECURITY, "req-range-6")
    assert out_of_range["status"] == STATUS_BLOCKED
    assert "超出" in message

    for index in range(1, 6):
        record, message, detail = _verify(
            f"BATCH-0010-{index:04d}", "东门", EAST_SECURITY, f"req-fill-{index}")
        assert record["status"] == STATUS_ADMITTED, message

    summary = batch_summary(BATCH_ID)
    assert summary["admitted_count"] == 5
    assert summary["remaining"] == 0

    extra, message, detail = _verify("BATCH-0010-0001", "东门", EAST_SECURITY, "req-extra")
    # 票号已入场，返回原回执而不是新增。
    assert extra["status"] == STATUS_ADMITTED
    assert detail["idempotent"] is True


def test_publish_rejects_quota_over_issued(east_batch):
    ticket_service = _ticket_service()
    entry, message = ticket_service.run_action(BATCH_ID, "发布票额", "东门")
    assert entry is not None
    entry, message = ticket_service.run_action(BATCH_ID, "发布票额", '{"入场入口": "东门", "发布票额": 9}')
    assert entry is not None
    assert "不能超过发行数量" in message
    assert int(entry["发布票额"]) == 5


def test_security_action_creates_receipt(east_batch):
    """安保的「核验入场」动作按已发布票额生成入口核验回执。"""
    _ticket_service().run_action(BATCH_ID, "发布票额", "东门")
    security_service = _security_service()
    entry, message = security_service.run_action(
        EAST_SECURITY, "核验入场",
        '{"票号": "BATCH-0010-0001", "入场入口": "东门", "提交标识": "req-security-action"}')
    assert entry is not None
    assert "回执" in message
    receipt = entry["最近核验回执"]
    assert receipt.startswith("HZ-")
    assert int(entry["入场核验数量"]) == 1

    record = [r for r in list_verifications(security_id=EAST_SECURITY) if r["回执编号"] == receipt]
    assert len(record) == 1
    assert record[0]["批次编号"] == "BATCH-0010"


def test_action_payload_accepts_direct_fields():
    """安保动作请求体可以直接带票号/入口/提交标识，不需要手写 JSON 备注。"""
    from app.schemas import ActionPayload

    payload = ActionPayload(action="核验入场", 票号="BATCH-0010-0001", 入场入口="东门", 提交标识="r-http")
    params = json.loads(payload.action_params() or "{}")
    assert params["票号"] == "BATCH-0010-0001"
    assert params["入场入口"] == "东门"
    assert params["提交标识"] == "r-http"

    legacy = ActionPayload(action="核验入场", remark='{"票号": "BATCH-0010-0002"}', 入场入口="东门")
    merged = json.loads(legacy.action_params() or "{}")
    assert merged["票号"] == "BATCH-0010-0002"
    assert merged["入场入口"] == "东门"

    plain = ActionPayload(action="撤回批次", remark="活动取消")
    assert plain.action_params() == "活动取消"


def test_admitted_ticket_survives_batch_revoke(east_batch):
    """已入场的票在批次撤回后再次提交，仍返回原回执，不被改写为已撤回。"""
    ticket_service = _ticket_service()
    ticket_service.run_action(BATCH_ID, "发布票额", "东门")
    first, message, detail = _verify("BATCH-0010-0001", "东门", EAST_SECURITY, "req-keep-1")
    receipt_no = detail["receipt"]["回执编号"]
    ticket_service.run_action(BATCH_ID, "撤回批次", "取消")

    again, message, detail = _verify("BATCH-0010-0001", "东门", EAST_SECURITY, "req-keep-1")
    assert again["status"] == STATUS_ADMITTED
    assert detail["receipt"]["回执编号"] == receipt_no
    # 换一个提交标识重试，也命中已入场回执而不是新增撤回记录。
    fresh, message, detail = _verify("BATCH-0010-0001", "东门", EAST_SECURITY, "req-keep-new")
    assert fresh["status"] == STATUS_ADMITTED
    assert detail["receipt"]["回执编号"] == receipt_no
    summary = batch_summary(BATCH_ID)
    assert summary["admitted_count"] == 1
    assert summary["revoked_count"] == 0


def test_scan_then_cross_gate_confirm_from_west(east_batch):
    """东门扫码的资料，换到西门确认时按跨区域拦截。"""
    _ticket_service().run_action(BATCH_ID, "发布票额", "东门")
    scan, message, detail = _verify(
        "BATCH-0010-0001", "东门", EAST_SECURITY, "req-scan-east", stage="scan")
    assert scan["status"] == STATUS_PENDING

    record, message, detail = submit_verification(
        ticket_no="BATCH-0010-0001", gate="西门", request_id="req-confirm-west",
        security_id=WEST_SECURITY, batch_id=BATCH_ID)
    assert record["status"] == STATUS_BLOCKED
    assert "跨区域" in message
    assert batch_summary(BATCH_ID)["admitted_count"] == 0
