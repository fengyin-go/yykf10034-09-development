"""入场核验查询服务：把入口核验回执作为可查询、可追溯的业务记录暴露出来。

只读模块：核验记录只能由安保单的「核验入场」或票务批次动作产生，
这里不提供登记入口，避免绕过票额和入口校验。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.admission import VERIFICATION_MODULE


class VerificationService(BaseModuleService):
    MODULE = VERIFICATION_MODULE
    ENTITY = "入场核验记录"
    OPERATION_TERM = "核验入场"
    LIST_FIELDS = [
        "批次ID", "批次编号", "票号", "入场入口", "回执编号",
        "入场时间", "提交标识", "安保单", "处理说明",
    ]
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER = ["扫码中", "已入场", "已撤回", "已拦截"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        return None, []

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "确认入场":
            from app.services.admission import confirm_verification
            entry, message, _ = confirm_verification(entry_id)
            if entry is not None:
                entry["status"] = entry.get("status", "")
            return entry, message
        return None, f"动作「{action}」不属于入场核验记录可执行范围"

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        items, total = super().list_entries(
            filters=filters, keyword=keyword, status=status, page=page, size=size
        )
        # 列表里统一用「核验状态」展示，避免和安保单状态混淆。
        for item in items:
            item["核验状态"] = item.get("status", "")
        return items, total
