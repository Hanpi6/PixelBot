"""统一异常定义。"""

from __future__ import annotations


class AppError(Exception):
    """应用基础异常，带错误码。"""

    code: str = "APP_ERROR"
    message: str = "应用错误"
    http_status: int = 500

    def __init__(self, message: str | None = None, *, detail: str | None = None):
        self.message = message or self.message
        self.detail = detail
        super().__init__(self.message)


class APIError(AppError):
    """外部 API 调用错误。"""

    code = "API_ERROR"
    http_status = 502


class APIRateLimitError(APIError):
    """外部 API 限流（429）。"""

    code = "API_RATE_LIMIT"
    http_status = 429


class APINotFoundError(APIError):
    """外部 API 返回 404（如玩家不存在）。"""

    code = "API_NOT_FOUND"
    http_status = 404
