from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response
from starlette.types import ASGIApp

from doceng.api.routes import ApiException, router
from doceng.api.schemas import ApiError, ErrorResponse, ValidationIssue
from doceng.application.rate_limiter import SlidingWindowRateLimiter
from doceng.config import Settings


def _trace_id_from_request(request: Request) -> UUID | None:
    value = request.headers.get("trace-id") or request.path_params.get("trace_id")
    if not isinstance(value, str):
        return None
    try:
        return UUID(value)
    except ValueError:
        return None


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app: ASGIApp,
        *,
        limiter: SlidingWindowRateLimiter,
    ) -> None:
        super().__init__(app)
        self._limiter = limiter

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        if (
            request.method != "POST"
            or request.url.path != "/v1/document-requests"
            or not request.headers.get("requestor-id")
        ):
            return await call_next(request)

        decision = self._limiter.check(request.headers["requestor-id"])
        headers = {
            "RateLimit-Limit": str(decision.limit),
            "RateLimit-Remaining": str(decision.remaining),
            "RateLimit-Reset": str(decision.reset_after),
        }
        if not decision.allowed:
            headers["Retry-After"] = str(decision.retry_after)
            error_response = ErrorResponse(
                trace_id=_trace_id_from_request(request),
                error=ApiError(
                    code="RATE_LIMIT_EXCEEDED",
                    category="rate_limit",
                    message="Submission rate limit exceeded.",
                    retryable=True,
                ),
            )
            return JSONResponse(
                status_code=429,
                content=error_response.model_dump(mode="json"),
                headers=headers,
            )

        response = await call_next(request)
        for name, value in headers.items():
            response.headers[name] = value
        return response


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or Settings()
    app = FastAPI(
        title="DocEng API",
        version="0.1.0",
        description="Contract scaffold for asynchronous document processing.",
    )
    app.include_router(router)
    app.add_middleware(
        RateLimitMiddleware,
        limiter=SlidingWindowRateLimiter(
            limit=app_settings.rate_limit_requests,
            window_seconds=app_settings.rate_limit_window_seconds,
        ),
    )

    @app.exception_handler(ApiException)
    async def handle_api_exception(
        request: Request,
        exc: ApiException,
    ) -> JSONResponse:
        response = ErrorResponse(
            trace_id=_trace_id_from_request(request),
            error=ApiError(
                code=exc.code,
                category=exc.category,
                message=exc.message,
                retryable=exc.retryable,
            ),
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=response.model_dump(mode="json"),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        response = ErrorResponse(
            trace_id=_trace_id_from_request(request),
            error=ApiError(
                code="REQUEST_VALIDATION_ERROR",
                category="validation",
                message="The request does not match the API contract.",
                retryable=False,
            ),
            issues=[
                ValidationIssue(
                    location=list(error["loc"]),
                    message=error["msg"],
                    type=error["type"],
                )
                for error in exc.errors()
            ],
        )
        return JSONResponse(
            status_code=422,
            content=response.model_dump(mode="json"),
        )

    return app


app = create_app()
