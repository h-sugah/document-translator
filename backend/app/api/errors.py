from __future__ import annotations

from fastapi import HTTPException


class ApiError(HTTPException):
    """{"error": {"code", "message", "detail"}} の形で返すエラー（基本設計書 6.1）。"""

    def __init__(self, status: int, code: str, message: str, detail: dict | None = None):
        super().__init__(status_code=status, detail={"code": code, "message": message, "detail": detail or {}})


def not_found(what: str = "見つかりません") -> ApiError:
    return ApiError(404, "NOT_FOUND", what)
