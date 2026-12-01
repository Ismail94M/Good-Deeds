from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core import health
from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.core.log_redaction import install_access_log_redaction
from app.core.security_headers import SecurityHeadersMiddleware
from app.modules.registry import load_modules, module_root_routers, module_routers


def create_app() -> FastAPI:
    settings = get_settings()
    # Uvicorn has configured its loggers before importing this module (security L1).
    install_access_log_redaction()
    app = FastAPI(title="Good Deeds API", version="0.1.0")
    # PT-001: defence-in-depth response headers (added before CORS so it runs outermost).
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    install_error_handlers(app)
    load_modules()
    app.include_router(health.router, prefix="/api")
    for router in module_routers():
        app.include_router(router, prefix="/api")
    # M6C D128: the public share page /s/{code} is served at the root, so the web origin's
    # proxy can forward /s/* unchanged.
    for router in module_root_routers():
        app.include_router(router)
    return app


app = create_app()
