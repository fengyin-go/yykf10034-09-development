"""票务领域服务：发布已发行票额、撤回批次，并把入口核验结果落到票务单上。

跨模块联动：
  - 发布票额后，入口岗才能按发布票额办理入场核验；
  - 撤回批次时读取实际核验记录，保留已入场回执、作废未使用票；
  - 票务单保留批次编号、入场入口和核验回执，换岗后仍可追溯。
"""
from __future__ import annotations

from typing import Any

from app.services.admission import (
    batch_no_of,
    normalize_gate,
    parse_remark,
    publish_batch,
    revoke_batch,
)
from app.services.base import BaseModuleService


class TicketService(BaseModuleService):
    MODULE = "ticket"
    ENTITY = "票务单"
    OPERATION_TERM = "核对票务"
    LIST_FIELDS = [
        "关联场地", "票种类型", "发行数量", "售出数量", "剩余数量", "票价",
        "销售渠道", "批次编号", "入场入口", "发布票额", "已入场数量",
        "最近核验回执", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联场地", "票种类型", "发行数量"]
    STATUS_ORDER = ["草稿", "待核对", "已核对", "已停售", "已发布", "已撤回"]
    ACTION_RULES = {
        "核对票务": "已核对",
        "加发票种": "待核对",
        "停止售卖": "已停售",
        "发布票额": "已发布",
        "发布已发行票额": "已发布",
        "撤回批次": "已撤回",
        "撤销批次": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回批次", "撤销批次"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        entry["批次编号"] = batch_no_of(entry)
        entry["入场入口"] = normalize_gate(values.get("入场入口") or "东门")
        entry["发布票额"] = 0
        entry["已入场数量"] = 0
        entry["最近核验回执"] = ""
        entry["入场核验记录"] = "[]"
        return entry, missing

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        params = parse_remark(remark)
        if action in ("发布票额", "发布已发行票额"):
            entry, message, _ = publish_batch(
                entry_id,
                gate=params.get("入场入口") or params.get("gate") or params.get("value"),
                quota=params.get("发布票额") or params.get("quota"),
                batch_no=params.get("批次编号") or params.get("batch_no"),
            )
            return entry, message
        if action in ("撤回批次", "撤销批次"):
            entry, message, _ = revoke_batch(
                entry_id,
                reason=params.get("撤回原因") or params.get("reason") or params.get("value"),
            )
            return entry, message

        entry, message = super().run_action(entry_id, action)
        if entry is not None and action == "停止售卖":
            # 停售只影响销售，不影响已发布票额的入场核验；保留追溯字段。
            entry["备注说明"] = entry.get("备注说明") or ""
        return entry, message
