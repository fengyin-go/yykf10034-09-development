"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

import json
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 入口核验等动作允许直接把票号、入口、提交标识放进请求体。
    model_config = {"extra": "allow"}

    def action_params(self) -> str | None:
        extra = dict(self.model_extra or {})
        if not extra:
            return self.remark
        params: dict[str, Any] = {"value": self.remark or ""}
        if self.remark:
            try:
                parsed = json.loads(self.remark)
                if isinstance(parsed, dict):
                    params.update(parsed)
            except ValueError:
                pass
        params.update(extra)
        return json.dumps(params, ensure_ascii=False)
