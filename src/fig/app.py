"""Build the application."""

from fastapi import FastAPI

from fig import __version__
from fig.api.registry import load_routers
from fig.config import Settings
from fig.db import Database, migrate
from fig.errors import install_error_handlers
from fig.frontend import Frontend
from fig.providers.service import ProviderService
from fig.security.middleware import install_security


def create_app(settings: Settings) -> FastAPI:
    """Migrate the database and put the routes together.

    Routes reach shared objects through request.app.state.settings, .db, and .providers.
    """
    db = Database(settings.data_dir / "fig.db")
    migrate(db)
    # The documentation pages load scripts from other sites, so there are none.
    app = FastAPI(title="fig", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.db = db
    app.state.providers = ProviderService(db, settings)
    install_error_handlers(app)
    install_security(app, settings)
    for router in load_routers():
        app.include_router(router)
    app.router.default = Frontend(settings.web_dir, app.router.default)
    return app


def create_app_from_env() -> FastAPI:
    """For `uvicorn --factory fig.app:create_app_from_env`."""
    return create_app(Settings.from_env())
