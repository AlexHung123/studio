"""Studio FastAPI application."""

from fastapi import FastAPI

from studio.config import load_settings


def create_app() -> FastAPI:
    load_settings()
    app = FastAPI(title="studio")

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
