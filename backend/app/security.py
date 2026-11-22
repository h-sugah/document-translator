"""ローカル専用の API を、ほかの Web サイトから呼ばせないための確認（基本設計書 10 章）。"""
from __future__ import annotations

from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

ALLOWED_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# ほかのサイトの iframe に画面を埋め込ませない（クリックジャッキング対策）。
# iframe の中からの操作は Origin が localhost になり、下の Origin の確認では防げないため
SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def _hostname(host_header: str) -> str:
    host_header = host_header.strip().lower()
    if host_header.startswith("["):  # [::1]:8765
        return host_header.split("]")[0] + "]"
    return host_header.rsplit(":", 1)[0] if ":" in host_header else host_header


def _forbidden(message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": "FORBIDDEN", "message": message, "detail": {}}}, status_code=403
    )


class LocalOnlyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await self._check(request) or await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        return response

    async def _check(self, request: Request):
        host = _hostname(request.headers.get("host", ""))
        if host not in ALLOWED_HOSTS:
            return _forbidden("このツールには localhost からのみアクセスできます")
        if request.method not in SAFE_METHODS:
            origin = request.headers.get("origin")
            # Origin がない（curl やテストなど）ものは通す。ブラウザーからは必ず付く
            if origin and urlsplit(origin).hostname not in ALLOWED_HOSTS:
                return _forbidden("ほかのサイトからの操作は受け付けません")
        return None
