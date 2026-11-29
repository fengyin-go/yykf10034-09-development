"""安保领域服务：入口岗按票务发布票额办理入场核验，并保存入口核验回执。

跨模块联动：
  - 确认安保后，安保单具备生成入口核验回执的资格；
  - 核验入场时读取票务批次发布票额和批次入口，跨区域提交直接拦截；
  - 同一提交标识重复提交只记一次入场；
  - 安保单保留核验回执和批次快照，换岗后仍可追溯已入场那一票的批次。
"""
from __future__ import annotations

from typing import Any

from app.services.admission import (
    detect_gate,
    list_verifications,
    normalize_gate,
    parse_remark,
    security_summary,
    submit_verification,
)
from app.services.base import BaseModuleService


class SecurityService(BaseModuleService):
    MODULE = "security"
    ENTITY = "安保单"
    OPERATION_TERM = "确认安保"
    LIST_FIELDS = [
        "安保区域", "安保人员", "执勤时段", "入场入口", "突发事件", "处理结果",
        "上报时间", "交接确认", "入场核验数量", "最近核验回执", "备注说明",
    ]
    REQUIRED_FIELDS = ["安保区域", "安保人员", "执勤时段"]
    STATUS_ORDER = ["草稿", "待确认", "已布防", "已撤防"]
    ACTION_RULES = {
        "确认安保": "已布防",
        "调整部署": "待确认",
        "撤防归档": "已撤防",
        "核验入场": "已布防",
    }
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        entry["入场入口"] = normalize_gate(
            values.get("入场入口") or detect_gate(entry.get("安保区域")) or "东门"
        )
        entry["入场核验数量"] = 0
        entry["最近核验回执"] = ""
        entry["入场核验记录"] = "[]"
        return entry, missing

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        security = self.get_entry(entry_id)
        if security is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "核验入场":
            return self._verify_entry(security, parse_remark(remark))

        entry, message = super().run_action(entry_id, action)
        if entry is not None and action == "确认安保":
            entry["入场入口"] = normalize_gate(
                entry.get("入场入口") or detect_gate(entry.get("安保区域")) or "东门"
            )
            summary = security_summary(entry_id)
            if summary.get("receipts"):
                message += f" | 本岗已生成 {len(summary['receipts'])} 张入口核验回执"
        return entry, message

    def _verify_entry(
        self, security: dict[str, Any], params: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        if security.get("status") not in ("已布防", "待确认"):
            return security, "安保单尚未布防或已撤防，不能办理入场核验"

        gate = (
            params.get("入口")
            or params.get("入场入口")
            or params.get("gate")
            or security.get("入场入口")
            or detect_gate(security.get("安保区域"))
            or "东门"
        )
        ticket_no = (
            params.get("票号")
            or params.get("ticket_no")
            or params.get("ticket")
            or params.get("value")
        )
        if not ticket_no:
            return security, "缺少票号，不能办理入场核验"

        request_id = params.get("提交标识") or params.get("request_id") or params.get("idempotency_key")
        stage = params.get("阶段") or params.get("stage") or "confirm"
        batch_id = params.get("批次ID") or params.get("batch_id")
        batch_no = params.get("批次编号") or params.get("batch_no")

        record, message, detail = submit_verification(
            ticket_no=str(ticket_no),
            gate=str(gate),
            request_id=str(request_id or ""),
            batch_id=int(batch_id) if str(batch_id or "").isdigit() else None,
            batch_no=str(batch_no) if batch_no else None,
            security_id=entry_id_of(security),
            stage=str(stage),
        )
        if record is None:
            return security, message

        summary = security_summary(int(security["id"]))
        security["入场核验数量"] = summary.get("admitted_count", 0)
        if detail.get("receipt"):
            security["最近核验回执"] = detail["receipt"].get("回执编号", "")
            security["最近核验时间"] = detail["receipt"].get("入场时间", "")
            security["最近核验票号"] = detail["receipt"].get("票号", "")
        return security, message


def entry_id_of(security: dict[str, Any]) -> int:
    return int(security.get("id", 0))
