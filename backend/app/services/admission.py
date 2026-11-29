"""入场核验领域逻辑：已发布票额、入口核验回执、批次撤回和核验追溯。

业务约束：
  - 票务单发布「已发行票额」后，票额才是入口岗可以核验入场的依据；
  - 每次完成入场都会生成一张与批次票额对得上的入口核验回执；
  - 同一票号只允许形成一次入场，断线重试按提交标识幂等返回原回执；
  - 核验入口必须与批次入场入口一致，跨区域核验直接拦截；
  - 批次撤回时读取实际核验记录：已入场回执保留，未完成的扫码和未使用票一并作废；
  - 回执保存入场当时的批次快照，换岗后仍可从票务或安保侧追溯。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from app.store import store

VERIFICATION_MODULE = "entry_verification"

STATUS_PENDING = "扫码中"
STATUS_ADMITTED = "已入场"
STATUS_VOIDED = "已撤回"
STATUS_BLOCKED = "已拦截"

ACTIVE_STATUSES = {STATUS_PENDING, STATUS_ADMITTED}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _text(value: Any) -> str:
    return str(value or "").strip()


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _rows() -> list[dict[str, Any]]:
    return store.rows(VERIFICATION_MODULE)


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def parse_remark(remark: str | None) -> dict[str, Any]:
    """动作备注允许直接写入口名，也允许传 JSON 参数。"""
    text = _text(remark)
    if not text:
        return {}
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return {"value": text}
    return payload if isinstance(payload, dict) else {"value": text}


def normalize_gate(value: Any) -> str:
    """把「东门 / 东门入口 / east gate」归一成同一个入口。"""
    text = _text(value).casefold().replace(" ", "")
    text = text.replace("gate", "").replace("入口", "").replace("通道", "")
    aliases = {
        "东": "东门",
        "东门": "东门",
        "east": "东门",
        "eastside": "东门",
        "西": "西门",
        "西门": "西门",
        "west": "西门",
        "westside": "西门",
        "南": "南门",
        "南门": "南门",
        "south": "南门",
        "北": "北门",
        "北门": "北门",
        "north": "北门",
    }
    return aliases.get(text, _text(value))


def detect_gate(value: Any) -> str:
    """从一段文字（安保区域、备注等）里识别入口；没有入口信息时返回空串。"""
    text = _text(value)
    if not text:
        return ""
    folded = text.casefold().replace(" ", "")
    for key in ("东门", "西门", "南门", "北门"):
        if key in text:
            return key
    for key, gate in (("east", "东门"), ("west", "西门"),
                      ("south", "南门"), ("north", "北门")):
        if key in folded:
            return gate
    if text in ("东", "西", "南", "北"):
        return normalize_gate(text)
    return ""


def batch_no_of(ticket: dict[str, Any]) -> str:
    return _text(ticket.get("批次编号")) or f"BATCH-{_to_int(ticket.get('id')):04d}"


def published_quota(ticket: dict[str, Any]) -> int:
    quota = _to_int(ticket.get("发布票额"))
    if quota > 0:
        return quota
    if _text(ticket.get("status")) == "已发布":
        return _to_int(ticket.get("发行数量"))
    return 0


def _find_ticket(batch_id: int | None, batch_no: str | None) -> dict[str, Any] | None:
    tickets = store.rows("ticket")
    if batch_id is not None:
        for ticket in tickets:
            if _to_int(ticket.get("id")) == _to_int(batch_id):
                return ticket
        return None
    wanted = _text(batch_no)
    if wanted:
        for ticket in tickets:
            if batch_no_of(ticket) == wanted or _text(ticket.get("票种类型")) == wanted:
                return ticket
    return None


def _find_ticket_by_ticket_no(ticket_no: Any) -> dict[str, Any] | None:
    """从票号前缀反查批次，供只传票号的入口岗使用。"""
    text = _text(ticket_no)
    if not text:
        return None
    matches = [
        ticket for ticket in store.rows("ticket")
        if text == batch_no_of(ticket) or text.startswith(batch_no_of(ticket) + "-")
    ]
    if not matches:
        return None
    # 批次编号互为前缀时取最长匹配，避免 BATCH-0010 抢走 BATCH-00100 的票。
    return max(matches, key=lambda ticket: len(batch_no_of(ticket)))


def _snapshot(ticket: dict[str, Any]) -> dict[str, Any]:
    return {
        "批次ID": _to_int(ticket.get("id")),
        "批次编号": batch_no_of(ticket),
        "票种类型": _text(ticket.get("票种类型")),
        "关联场地": _text(ticket.get("关联场地")),
        "入场入口": _text(ticket.get("入场入口")),
        "发布票额": published_quota(ticket),
        "发行数量": _to_int(ticket.get("发行数量")),
    }


def _verifications_for(batch_id: int) -> list[dict[str, Any]]:
    return [row for row in _rows() if _to_int(row.get("批次ID")) == _to_int(batch_id)]


def _admitted_for(batch_id: int) -> list[dict[str, Any]]:
    return [row for row in _verifications_for(batch_id)
            if row.get("status") == STATUS_ADMITTED]


def _find_by_request(request_id: str) -> dict[str, Any] | None:
    wanted = _text(request_id)
    if not wanted:
        return None
    for row in _rows():
        if _text(row.get("提交标识")) == wanted:
            return row
    return None


def _find_ticket_record(batch_id: int, ticket_no: str) -> dict[str, Any] | None:
    """同一票号只保留一条有效核验记录（已拦截的尝试不占票）。"""
    for row in _verifications_for(batch_id):
        if _text(row.get("票号")) != ticket_no:
            continue
        if row.get("status") in (STATUS_PENDING, STATUS_ADMITTED, STATUS_VOIDED):
            return row
    return None


def _next_id() -> int:
    return max((_to_int(row.get("id")) for row in _rows()), default=0) + 1


def normalize_ticket_no(batch_no: str, raw: Any) -> tuple[str, int]:
    """返回（规范票号, 票序号）。票序号必须落在 1..已发布票额内。"""
    text = _text(raw)
    if not text:
        return "", 0
    groups = re.findall(r"\d+", text)
    if not groups:
        return "", 0
    index = _to_int(groups[-1])
    canonical = f"{batch_no}-{index:04d}"
    return canonical, index


def _receipt(record: dict[str, Any]) -> dict[str, Any] | None:
    if record.get("status") != STATUS_ADMITTED:
        return None
    snapshot: Any = record.get("批次快照") or {}
    if isinstance(snapshot, str):
        try:
            snapshot = json.loads(snapshot)
        except (TypeError, ValueError):
            snapshot = {"批次快照": snapshot}
    return {
        "回执编号": record.get("回执编号", ""),
        "核验状态": record.get("status", ""),
        "批次ID": record.get("批次ID"),
        "批次编号": record.get("批次编号", ""),
        "票号": record.get("票号", ""),
        "入场入口": record.get("入场入口", ""),
        "入场时间": record.get("入场时间", ""),
        "发布票额": record.get("发布票额", 0),
        "提交标识": record.get("提交标识", ""),
        "安保单": record.get("安保单"),
        "批次快照": snapshot,
        "处理说明": record.get("处理说明", ""),
    }


def _record_summary(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record.get("id"),
        "status": record.get("status", ""),
        "核验状态": record.get("status", ""),
        "回执编号": record.get("回执编号", ""),
        "批次ID": record.get("批次ID"),
        "批次编号": record.get("批次编号", ""),
        "票号": record.get("票号", ""),
        "入场入口": record.get("入场入口", ""),
        "提交标识": record.get("提交标识", ""),
        "安保单": record.get("安保单"),
        "扫码时间": record.get("扫码时间", ""),
        "入场时间": record.get("入场时间", ""),
        "发布票额": record.get("发布票额", 0),
        "批次快照": record.get("批次快照", ""),
        "处理说明": record.get("处理说明", ""),
        "撤回时间": record.get("撤回时间", ""),
    }


def _refresh_ticket_trace(ticket: dict[str, Any]) -> None:
    batch_id = _to_int(ticket.get("id"))
    admitted = _admitted_for(batch_id)
    summaries = [_record_summary(row) for row in admitted]
    ticket["已入场数量"] = len(admitted)
    ticket["入场核验记录"] = _dumps(summaries)
    if admitted:
        latest = admitted[-1]
        ticket["最近核验回执"] = latest.get("回执编号", "")
        ticket["最后入场时间"] = latest.get("入场时间", "")
    else:
        ticket["最近核验回执"] = ticket.get("最近核验回执", "")
        ticket["最后入场时间"] = ticket.get("最后入场时间", "")


def _refresh_security_trace(security_id: int | None) -> None:
    if security_id is None:
        return
    security = store.find("security", _to_int(security_id))
    if security is None:
        return
    rows = [row for row in _rows()
            if _to_int(row.get("安保单")) == _to_int(security_id)]
    admitted = [row for row in rows if row.get("status") == STATUS_ADMITTED]
    security["入场核验数量"] = len(admitted)
    security["入场核验记录"] = _dumps([_record_summary(row) for row in rows])
    if admitted:
        latest = admitted[-1]
        security["最近核验回执"] = latest.get("回执编号", "")
        security["最近核验时间"] = latest.get("入场时间", "")
        security["最近核验票号"] = latest.get("票号", "")


def publish_batch(
    ticket_id: int,
    *,
    gate: str | None = None,
    quota: int | None = None,
    batch_no: str | None = None,
) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
    """发布已发行票额：把批次票额发布给指定入口岗。"""
    ticket = store.find("ticket", _to_int(ticket_id))
    if ticket is None:
        return None, f"票务单 {ticket_id} 不存在或已归档", {}

    if ticket.get("status") == "已撤回":
        return None, "该批次已撤回，不能重新发布票额", {"batch": _snapshot(ticket)}

    issued = _to_int(ticket.get("发行数量"))
    publish_quota = _to_int(quota) or _to_int(ticket.get("发布票额")) or issued
    if publish_quota <= 0:
        return None, "发行数量为 0，无法发布票额", {"batch": _snapshot(ticket)}
    if issued > 0 and publish_quota > issued:
        return ticket, f"发布票额不能超过发行数量 {issued}", {"batch": _snapshot(ticket)}

    gate_value = _text(gate) or _text(ticket.get("入场入口")) or "东门"
    already_published = _text(ticket.get("status")) == "已发布" and _to_int(ticket.get("发布票额")) > 0
    ticket["批次编号"] = _text(batch_no) or batch_no_of(ticket)
    ticket["入场入口"] = normalize_gate(gate_value)
    ticket["发布票额"] = publish_quota
    ticket["status"] = "已发布"
    ticket["pending"] = False
    ticket["abnormal"] = False
    ticket["发布时间"] = ticket.get("发布时间") or _now()
    _refresh_ticket_trace(ticket)

    detail = {
        "batch": _snapshot(ticket),
        "published_quota": publish_quota,
        "issued_quota": issued,
        "ticket_numbers": [
            f"{batch_no_of(ticket)}-{index:04d}" for index in range(1, publish_quota + 1)
        ],
        "idempotent": already_published,
    }
    if already_published:
        return ticket, f"批次 {batch_no_of(ticket)} 已发布票额 {publish_quota} 张，无需重复发布", detail
    return (
        ticket,
        f"已发布票额 {publish_quota} 张，批次 {batch_no_of(ticket)} 由{normalize_gate(gate_value)}核验入场",
        detail,
    )


def _settlement_detail(ticket: dict[str, Any], *, idempotent: bool) -> dict[str, Any]:
    batch_id = _to_int(ticket.get("id"))
    quota = published_quota(ticket)
    admitted = _admitted_for(batch_id)
    pending = [row for row in _verifications_for(batch_id)
               if row.get("status") == STATUS_PENDING]
    voided = [row for row in _verifications_for(batch_id)
              if row.get("status") == STATUS_VOIDED]
    admitted_tickets = {_text(row.get("票号")) for row in admitted}
    unused_numbers = [
        f"{batch_no_of(ticket)}-{index:04d}"
        for index in range(1, quota + 1)
        if f"{batch_no_of(ticket)}-{index:04d}" not in admitted_tickets
    ]
    return {
        "batch": _snapshot(ticket),
        "published_quota": quota,
        "admitted_count": len(admitted),
        "admitted": [_receipt(row) for row in admitted],
        "settled_pending": [_record_summary(row) for row in voided
                            if row.get("撤回时间")],
        "unused_count": max(quota - len(admitted), 0),
        "unused_ticket_numbers": unused_numbers,
        "idempotent": idempotent,
        "decision": (
            f"撤回读取实际核验：{len(admitted)} 张已完成入场并保留回执，"
            f"{max(quota - len(admitted), 0)} 张未使用票作废"
        ),
    }


def revoke_batch(
    ticket_id: int, *, reason: str | None = None
) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
    """票务撤回批次：读取实际核验，保留已入场回执，作废未使用票。"""
    ticket = store.find("ticket", _to_int(ticket_id))
    if ticket is None:
        return None, f"票务单 {ticket_id} 不存在或已归档", {}
    if _text(ticket.get("status")) == "已撤回":
        return ticket, "该批次已撤回，无需重复撤回", _settlement_detail(ticket, idempotent=True)

    quota = published_quota(ticket)
    if quota <= 0:
        # 没有发布过票额也允许撤回，但需要按发行数量给出可追溯结论。
        quota = _to_int(ticket.get("发行数量"))
        ticket["发布票额"] = quota
    ticket["批次编号"] = batch_no_of(ticket)

    admitted = _admitted_for(_to_int(ticket.get("id")))
    admitted_tickets = {_text(row.get("票号")) for row in admitted}
    revoke_time = _now()
    reason_text = _text(reason) or "票务撤回批次"

    for row in _verifications_for(_to_int(ticket.get("id"))):
        if row.get("status") == STATUS_PENDING:
            row["status"] = STATUS_VOIDED
            row["pending"] = False
            row["abnormal"] = True
            row["撤回时间"] = revoke_time
            row["处理说明"] = "批次撤回时扫码尚未完成，按未使用票处理，未形成入场"
            row["撤回处理"] = "扫码未完成 → 作废"
        elif row.get("status") == STATUS_ADMITTED:
            row["撤回处理"] = "撤回前已完成入场，入口核验回执保留"
            row["处理说明"] = row.get("处理说明") or "入场有效"

    ticket["status"] = "已撤回"
    ticket["pending"] = False
    ticket["abnormal"] = False
    ticket["撤回时间"] = revoke_time
    ticket["撤回原因"] = reason_text
    ticket["已入场数量"] = len(admitted)
    ticket["撤回数量"] = max(quota - len(admitted), 0)
    ticket["剩余数量"] = 0
    _refresh_ticket_trace(ticket)

    detail = _settlement_detail(ticket, idempotent=False)
    detail["decision"] = (
        f"撤回读取实际核验：{len(admitted)} 张已完成入场并保留回执，"
        f"{max(quota - len(admitted), 0)} 张未使用票作废"
    )
    # 撤回结论快照落到票务单上，重新进入票务时可以直接追溯。
    ticket["撤回核验快照"] = _dumps(detail)
    ticket["撤回结果"] = detail["decision"]
    for security_id in {_to_int(row.get("安保单")) for row in _verifications_for(_to_int(ticket.get("id")))
                        if row.get("安保单") is not None}:
        _refresh_security_trace(security_id)

    return ticket, f"批次 {batch_no_of(ticket)} 已撤回；{detail['decision']}", detail


def _new_record(
    ticket: dict[str, Any],
    *,
    ticket_no: str,
    gate: str,
    request_id: str,
    security_id: int | None,
) -> dict[str, Any]:
    record = {
        "id": _next_id(),
        "status": STATUS_PENDING,
        "pending": True,
        "abnormal": False,
        "核验状态": STATUS_PENDING,
        "回执编号": "",
        "批次ID": _to_int(ticket.get("id")),
        "批次编号": batch_no_of(ticket),
        "票号": ticket_no,
        "入场入口": normalize_gate(gate),
        "提交标识": _text(request_id),
        "安保单": security_id,
        "扫码时间": _now(),
        "入场时间": "",
        "发布票额": published_quota(ticket),
        "批次快照": _dumps(_snapshot(ticket)),
        "处理说明": "",
        "撤回时间": "",
        "撤回处理": "",
    }
    _rows().append(record)
    return record


def _mark_blocked(record: dict[str, Any], message: str) -> None:
    record["status"] = STATUS_BLOCKED
    record["pending"] = False
    record["abnormal"] = True
    record["核验状态"] = STATUS_BLOCKED
    record["回执编号"] = ""
    record["处理说明"] = message


def _mark_voided(record: dict[str, Any], message: str) -> None:
    record["status"] = STATUS_VOIDED
    record["pending"] = False
    record["abnormal"] = True
    record["核验状态"] = STATUS_VOIDED
    record["回执编号"] = ""
    record["撤回时间"] = record.get("撤回时间") or _now()
    record["撤回处理"] = "批次已撤回 → 作废"
    record["处理说明"] = message


def _mark_admitted(record: dict[str, Any], ticket: dict[str, Any]) -> None:
    record["status"] = STATUS_ADMITTED
    record["pending"] = False
    record["abnormal"] = False
    record["核验状态"] = STATUS_ADMITTED
    record["回执编号"] = record.get("回执编号") or f"HZ-{_to_int(record.get('id')):06d}"
    record["入场时间"] = _now()
    record["票号"] = record.get("票号") or ""
    record["发布票额"] = published_quota(ticket)
    record["批次快照"] = record.get("批次快照") or _dumps(_snapshot(ticket))
    record["处理说明"] = "入场核验通过，回执已生成"
    record["撤回时间"] = ""
    record["撤回处理"] = ""


def _detail(
    record: dict[str, Any] | None,
    ticket: dict[str, Any] | None,
    *,
    idempotent: bool = False,
    message: str = "",
) -> dict[str, Any]:
    status = record.get("status") if record else ""
    return {
        "ok": status in ACTIVE_STATUSES,
        "admitted": status == STATUS_ADMITTED,
        "idempotent": idempotent,
        "message": message,
        "verification": _record_summary(record) if record else None,
        "receipt": _receipt(record) if record else None,
        "batch": _snapshot(ticket) if ticket else None,
        "summary": batch_summary(_to_int(ticket.get("id"))) if ticket else None,
    }


def _finalize(
    record: dict[str, Any],
    ticket: dict[str, Any],
    *,
    gate_input: str | None,
    ticket_no: str,
    ticket_index: int,
    request_id: str,
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    batch_id = _to_int(ticket.get("id"))
    quota = published_quota(ticket)

    # 0. 已入场的票永远返回原回执：批次后来撤回也不会改写已完成入场。
    if record.get("status") == STATUS_ADMITTED:
        _refresh_ticket_trace(ticket)
        _refresh_security_trace(record.get("安保单"))
        return record, f"该票已入场，回执 {record.get('回执编号')}，不重复记录", _detail(
            record, ticket, idempotent=True, message="重复核验返回原回执")

    # 1. 批次撤回后，扫码或确认都得到同一个「已撤回」结论。
    if _text(ticket.get("status")) == "已撤回":
        if record.get("status") != STATUS_VOIDED:
            _mark_voided(record, "批次已撤回，该票按未使用票处理，不能入场")
        _refresh_ticket_trace(ticket)
        _refresh_security_trace(record.get("安保单"))
        return record, "批次已撤回，该票未入场；核验结论与票务撤回结果一致", _detail(
            record, ticket, idempotent=True, message="批次已撤回")

    # 2. 入口必须与批次发布时指定的入口一致，东门票不能在西门形成入场。
    batch_gate = normalize_gate(ticket.get("入场入口"))
    request_gate = normalize_gate(gate_input)
    if batch_gate and request_gate and batch_gate != request_gate:
        _mark_blocked(record, f"跨区域核验：批次入口为{batch_gate}，本次提交入口为{request_gate}，已拦截")
        _refresh_security_trace(record.get("安保单"))
        return record, f"跨区域核验已拦截：{batch_gate}票不能在{request_gate}形成入场", _detail(
            record, ticket, message="跨区域核验已拦截")

    # 3. 未发布票额的批次不能办理入场。
    if _text(ticket.get("status")) != "已发布" or quota <= 0:
        _mark_blocked(record, "批次尚未发布票额，不能生成入口核验回执")
        _refresh_security_trace(record.get("安保单"))
        return record, "批次尚未发布已发行票额，入场核验被拦截", _detail(
            record, ticket, message="批次未发布票额")

    # 4. 票号必须落在已发布票额范围内。
    if ticket_index <= 0 or ticket_index > quota:
        _mark_blocked(record, f"票号不在已发布票额范围内（1-{quota}）")
        _refresh_security_trace(record.get("安保单"))
        return record, f"票号 {ticket_no or '空'} 超出已发布票额 {quota} 张，不能入场", _detail(
            record, ticket, message="票号超出票额")

    # 5. 同一票号只记一次入场；重复核验返回原回执。
    for other in _admitted_for(batch_id):
        if _text(other.get("票号")) == ticket_no and _to_int(other.get("id")) != _to_int(record.get("id")):
            _refresh_ticket_trace(ticket)
            _refresh_security_trace(record.get("安保单"))
            return other, f"该票已入场，回执 {other.get('回执编号')} 已存在，不重复记录", _detail(
                other, ticket, idempotent=True, message="重复核验返回原回执")

    # 6. 已发布票额是入场上限。
    if len(_admitted_for(batch_id)) >= quota:
        _mark_blocked(record, f"已发布票额 {quota} 张已全部核验入场")
        _refresh_security_trace(record.get("安保单"))
        return record, f"已发布票额 {quota} 张已用完，不能继续入场", _detail(
            record, ticket, message="票额已用完")

    _mark_admitted(record, ticket)
    _refresh_ticket_trace(ticket)
    _refresh_security_trace(record.get("安保单"))
    return record, f"入场核验通过，回执 {record['回执编号']}", _detail(
        record, ticket, message="入场核验通过")


def submit_verification(
    *,
    ticket_no: str,
    gate: str,
    request_id: str,
    batch_id: int | None = None,
    batch_no: str | None = None,
    security_id: int | None = None,
    stage: str = "confirm",
) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
    """提交一次入口核验。stage=scan 只扫码，stage=confirm 完成入场。"""
    stage_value = _text(stage).casefold()
    is_scan = stage_value in {"scan", "扫码", "扫码中"}
    request_key = _text(request_id)

    # 断线重试：同一提交标识永远返回同一条核验记录，不新增入场。
    existing = _find_by_request(request_key) if request_key else None
    if existing is not None:
        ticket = _find_ticket(_to_int(existing.get("批次ID")), None)
        if ticket is None:
            return existing, "重复提交，返回原核验结果", _detail(
                existing, ticket, idempotent=True, message="幂等命中")
        # 扫码后断线，重试仍停在扫码阶段，不提前形成入场。
        if is_scan:
            return existing, (
                f"扫码已登记，票号 {existing.get('票号')} 待确认入场"
                if existing.get("status") == STATUS_PENDING else _text(existing.get("处理说明"))
            ), _detail(existing, ticket, idempotent=True, message="幂等命中")
        if existing.get("status") == STATUS_PENDING:
            _, _, _ = _finalize(
                existing,
                ticket,
                gate_input=gate or existing.get("入场入口"),
                ticket_no=_text(existing.get("票号")),
                ticket_index=parse_ticket_index(ticket, existing.get("票号")),
                request_id=request_key,
            )
        if existing.get("status") == STATUS_ADMITTED:
            return existing, f"入场核验通过，回执 {existing['回执编号']}", _detail(
                existing, ticket, idempotent=True, message="重复提交返回原回执")
        return existing, _text(existing.get("处理说明")) or "重复提交，返回原核验结果", _detail(
            existing, ticket, idempotent=True, message="幂等命中")

    ticket = _find_ticket(batch_id, batch_no) or _find_ticket_by_ticket_no(ticket_no)
    if ticket is None:
        return None, "未找到票务批次，不能办理入场核验", {"ok": False, "message": "未找到票务批次"}

    canonical_no, ticket_index = normalize_ticket_no(batch_no_of(ticket), ticket_no)
    quota = published_quota(ticket)
    prior = _find_ticket_record(_to_int(ticket.get("id")), canonical_no)

    # 同一票号已经形成入场：无论提交标识是否相同，都返回原回执，不新增记录。
    if prior is not None and prior.get("status") == STATUS_ADMITTED and not is_scan:
        return prior, f"该票已入场，回执 {prior.get('回执编号')} 已存在，不重复记录", _detail(
            prior, ticket, idempotent=True, message="同一票号重复核验返回原回执")

    # 扫码后确认走同一条记录；批次撤回后仍用原记录给出统一结论。
    if prior is not None and prior.get("status") in (
        STATUS_PENDING, STATUS_VOIDED, STATUS_BLOCKED
    ) and not is_scan:
        if prior.get("status") == STATUS_PENDING:
            # 确认时以本次提交的入口重新校验，防止扫码后换岗跨区域确认。
            prior["入场入口"] = normalize_gate(gate or prior.get("入场入口"))
            prior["安保单"] = security_id if security_id is not None else prior.get("安保单")
        return _finalize(
            prior,
            ticket,
            gate_input=gate or prior.get("入场入口"),
            ticket_no=_text(prior.get("票号")),
            ticket_index=parse_ticket_index(ticket, prior.get("票号")),
            request_id=request_key or _text(prior.get("提交标识")),
        )
    if prior is not None and is_scan and prior.get("status") == STATUS_PENDING:
        return prior, f"扫码已登记，票号 {prior.get('票号')} 待确认入场", _detail(
            prior, ticket, idempotent=True, message="重复扫码返回原记录")

    record = _new_record(
        ticket,
        ticket_no=canonical_no or _text(ticket_no),
        gate=gate or _text(ticket.get("入场入口")),
        request_id=request_key,
        security_id=security_id,
    )
    record["入场入口"] = normalize_gate(gate or _text(ticket.get("入场入口")))

    if is_scan:
        # 扫码到一半：记录已扫码但未完成入场，不生成回执、不占入场名额。
        if _text(ticket.get("status")) == "已撤回":
            _mark_voided(record, "批次已撤回，扫码不能形成入场")
            _refresh_ticket_trace(ticket)
            _refresh_security_trace(security_id)
            return record, "批次已撤回，该票按未使用票处理，不能入场", _detail(
                record, ticket, message="批次已撤回")
        batch_gate = normalize_gate(ticket.get("入场入口"))
        if batch_gate and normalize_gate(gate) and batch_gate != normalize_gate(gate):
            _mark_blocked(record, f"跨区域核验：批次入口为{batch_gate}，扫码入口为{normalize_gate(gate)}")
            _refresh_security_trace(security_id)
            return record, "跨区域扫码已拦截，未形成入场", _detail(
                record, ticket, message="跨区域扫码被拦截")
        if _text(ticket.get("status")) != "已发布" or quota <= 0:
            _mark_blocked(record, "批次尚未发布票额，扫码不能入场")
            _refresh_security_trace(security_id)
            return record, "批次尚未发布已发行票额，扫码被拦截", _detail(
                record, ticket, message="批次未发布票额")
        return record, f"扫码完成，票号 {record['票号']} 待确认入场", _detail(
            record, ticket, message="扫码完成，待确认")

    return _finalize(
        record,
        ticket,
        gate_input=gate or _text(ticket.get("入场入口")),
        ticket_no=record.get("票号", ""),
        ticket_index=ticket_index,
        request_id=request_key,
    )


def parse_ticket_index(ticket: dict[str, Any], ticket_no: Any) -> int:
    _, index = normalize_ticket_no(batch_no_of(ticket), ticket_no)
    return index


def confirm_verification(identifier: str | int) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
    record = find_verification(identifier)
    if record is None:
        return None, f"核验记录 {identifier} 不存在", {"ok": False}
    ticket = _find_ticket(_to_int(record.get("批次ID")), None)
    if ticket is None:
        return None, "核验记录关联的票务批次不存在", _detail(record, None)
    if record.get("status") == STATUS_ADMITTED:
        return record, f"该票已入场，回执 {record.get('回执编号')}", _detail(
            record, ticket, idempotent=True, message="重复确认返回原回执")
    if record.get("status") in (STATUS_VOIDED, STATUS_BLOCKED):
        return record, _text(record.get("处理说明")) or "该核验记录已失效", _detail(
            record, ticket, idempotent=True, message="核验记录已失效")
    return _finalize(
        record,
        ticket,
        gate_input=record.get("入场入口"),
        ticket_no=_text(record.get("票号")),
        ticket_index=parse_ticket_index(ticket, record.get("票号")),
        request_id=_text(record.get("提交标识")),
    )


def find_verification(identifier: str | int) -> dict[str, Any] | None:
    text = _text(identifier)
    if text.isdigit():
        for row in _rows():
            if _to_int(row.get("id")) == _to_int(text):
                return row
    for row in _rows():
        if _text(row.get("回执编号")) == text:
            return row
    return None


def list_verifications(
    *, batch_id: int | None = None, security_id: int | None = None,
    ticket_no: str | None = None, status: str | None = None,
) -> list[dict[str, Any]]:
    rows = list(_rows())
    if batch_id is not None:
        rows = [row for row in rows if _to_int(row.get("批次ID")) == _to_int(batch_id)]
    if security_id is not None:
        rows = [row for row in rows if _to_int(row.get("安保单")) == _to_int(security_id)]
    if _text(ticket_no):
        rows = [row for row in rows if _text(row.get("票号")) == _text(ticket_no)]
    if _text(status):
        rows = [row for row in rows if _text(row.get("status")) == _text(status)]
    return rows


def batch_summary(ticket_id: int) -> dict[str, Any]:
    ticket = store.find("ticket", _to_int(ticket_id))
    if ticket is None:
        return {}
    batch_id = _to_int(ticket.get("id"))
    rows = _verifications_for(batch_id)
    admitted = [row for row in rows if row.get("status") == STATUS_ADMITTED]
    pending = [row for row in rows if row.get("status") == STATUS_PENDING]
    voided = [row for row in rows if row.get("status") == STATUS_VOIDED]
    blocked = [row for row in rows if row.get("status") == STATUS_BLOCKED]
    quota = published_quota(ticket)
    revoked = _text(ticket.get("status")) == "已撤回"
    remaining = 0 if revoked else max(quota - len(admitted), 0)
    return {
        "batch": _snapshot(ticket),
        "status": _text(ticket.get("status")),
        "revoked": revoked,
        "published_quota": quota,
        "admitted_count": len(admitted),
        "pending_count": len(pending),
        "revoked_count": len(voided),
        "blocked_count": len(blocked),
        "remaining": remaining,
        "unused_count": max(quota - len(admitted), 0),
        "verifications": [_record_summary(row) for row in rows],
        "revocation": {
            "撤回时间": ticket.get("撤回时间", ""),
            "撤回原因": ticket.get("撤回原因", ""),
            "撤回结果": ticket.get("撤回结果", ""),
        },
    }


def security_summary(security_id: int) -> dict[str, Any]:
    security = store.find("security", _to_int(security_id))
    if security is None:
        return {}
    rows = list_verifications(security_id=security_id)
    admitted = [row for row in rows if row.get("status") == STATUS_ADMITTED]
    return {
        "security": security,
        "admitted_count": len(admitted),
        "verifications": [_record_summary(row) for row in rows],
        "receipts": [_receipt(row) for row in admitted],
    }
