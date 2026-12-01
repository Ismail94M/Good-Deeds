"""Errors that services raise for the API to turn into HTTP responses."""

import json
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response


class AppError(Exception):
    status_code = 400

    def __init__(
        self, detail: str, *, code: str | None = None, extra: Mapping[str, Any] | None = None
    ) -> None:
        """``extra`` adds fields to the JSON body next to ``detail`` and ``code`` (it can never
        replace them). Use it only where the design allows (docs/M2-DESIGN.md D27)."""
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.extra: dict[str, Any] = dict(extra or {})


class NotFound(AppError):
    status_code = 404


class Conflict(AppError):
    status_code = 409


class Unauthorized(AppError):
    status_code = 401


class Forbidden(AppError):
    status_code = 403


class Gone(AppError):
    status_code = 410


class TooManyRequests(AppError):
    status_code = 429


def _safe_json(status_code: int, body: Any) -> Response:
    """Serialise with ``ensure_ascii`` so a NUL byte or lone UTF-16 surrogate echoed from the
    request (PT-002) becomes a ``\\uXXXX`` escape instead of crashing the UTF-8 response encoder
    with a 500. ``JSONResponse`` renders with ``ensure_ascii=False``, which is what blew up."""
    content = json.dumps(body, ensure_ascii=True, separators=(",", ":"))
    return Response(content=content, status_code=status_code, media_type="application/json")


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _handle(_: Request, exc: AppError) -> Response:
        body: dict[str, Any] = {"detail": exc.detail}
        if exc.code:
            body["code"] = exc.code
        body.update((k, v) for k, v in exc.extra.items() if k not in ("detail", "code"))
        return _safe_json(exc.status_code, body)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(_: Request, exc: RequestValidationError) -> Response:
        # Mirrors FastAPI's default 422 body, but encodes safely (PT-002): a lone surrogate in
        # the echoed ``input`` would otherwise raise UnicodeEncodeError while rendering.
        return _safe_json(422, {"detail": jsonable_encoder(exc.errors())})
