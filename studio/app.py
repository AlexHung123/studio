"""Studio FastAPI application."""

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler as fastapi_http_exception_handler

from studio.auth import RequireUserIdMiddleware, http_error_response
from studio.config import load_settings


def create_app() -> FastAPI:
    load_settings()
    app = FastAPI(title="studio")
    app.add_middleware(RequireUserIdMiddleware)

    @app.exception_handler(HTTPException)
    async def unwrap_http_exception(request: Request, exc: HTTPException):
        if isinstance(exc.detail, dict):
            return http_error_response(exc.status_code, exc.detail)
        return await fastapi_http_exception_handler(request, exc)

    @app.get("/health")
    def health() -> dict:
        return {
            "ok": True,
            "service": "studio",
            "queue": {"llm": 0, "media": 0},
            "llm_busy": False,
            "media_busy": False,
        }

    return app


app = create_app()
