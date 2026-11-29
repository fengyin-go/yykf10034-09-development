"""入口核验专用接口：发布票额、入场扫码/确认、批次撤回结论和追溯查询。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.admission import (
    batch_summary,
    confirm_verification,
    list_verifications,
    normalize_gate,
    publish_batch,
    revoke_batch,
    security_summary,
    submit_verification,
)

router = APIRouter(prefix="/api/entry", tags=["入口核验"])


class PublishPayload(BaseModel):
    batch_id: int | None = None
    gate: str = "东门"
    quota: int | None = None
    batch_no: str | None = None


class VerifyPayload(BaseModel):
    ticket_no: str
    gate: str
    security_id: int | None = None
    batch_id: int | None = None
    batch_no: str | None = None
    request_id: str | None = None
    stage: str = "confirm"


class RevokePayload(BaseModel):
    reason: str | None = None


@router.get("/batches/{ticket_id}")
def get_batch(ticket_id: int) -> dict[str, Any]:
    """批次票额与核验汇总：票务撤回、入口换岗后都能按批次追溯。"""
    summary = batch_summary(ticket_id)
    if not summary:
        raise HTTPException(status_code=404, detail=f"票务单 {ticket_id} 不存在或已归档")
    return summary


@router.post("/batches/{ticket_id}/publish")
def publish(ticket_id: int, payload: PublishPayload) -> dict[str, Any]:
    entry, message, detail = publish_batch(
        ticket_id, gate=payload.gate, quota=payload.quota, batch_no=payload.batch_no
    )
    return {"ok": entry is not None, "message": message, "batch": detail, "entry": entry}


@router.post("/batches/{ticket_id}/revoke")
def revoke(ticket_id: int, payload: RevokePayload) -> dict[str, Any]:
    entry, message, detail = revoke_batch(ticket_id, reason=payload.reason)
    return {"ok": entry is not None, "message": message, "batch": detail, "entry": entry}


@router.post("/verify")
def verify(payload: VerifyPayload) -> dict[str, Any]:
    record, message, detail = submit_verification(
        ticket_no=payload.ticket_no,
        gate=normalize_gate(payload.gate),
        request_id=payload.request_id or "",
        batch_id=payload.batch_id,
        batch_no=payload.batch_no,
        security_id=payload.security_id,
        stage=payload.stage,
    )
    return {
        "ok": record is not None and record.get("status") == "已入场",
        "message": message,
        **detail,
    }


@router.post("/verifications/{identifier}/confirm")
def confirm(identifier: str) -> dict[str, Any]:
    record, message, detail = confirm_verification(identifier)
    return {
        "ok": record is not None and record.get("status") == "已入场",
        "message": message,
        **detail,
    }


@router.get("/verifications")
def list_records(
    batch_id: int | None = None,
    security_id: int | None = None,
    ticket_no: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    rows = list_verifications(
        batch_id=batch_id, security_id=security_id, ticket_no=ticket_no, status=status
    )
    return {"items": rows, "total": len(rows)}


@router.get("/security/{security_id}")
def get_security_records(security_id: int) -> dict[str, Any]:
    summary = security_summary(security_id)
    if not summary:
        raise HTTPException(status_code=404, detail=f"安保单 {security_id} 不存在或已归档")
    return summary


@router.get("/knows/{query}")
def lookup(query: str) -> dict[str, Any]:
    """按票号或回执编号反查核验记录。"""
    rows = list_verifications(ticket_no=query)
    if not rows:
        rows = [row for row in list_verifications() if row.get("回执编号") == query]
    return {"items": rows, "total": len(rows)}
