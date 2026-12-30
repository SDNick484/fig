"""Build the application."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from fig import __version__
from fig.api import mcp
from fig.api.radio import MOST_TRIES
from fig.api.registry import load_routers
from fig.config import Settings
from fig.covers.search import CoverSearch
from fig.db import Database, migrate
from fig.errors import install_error_handlers
from fig.frontend import Frontend
from fig.jobs.queue import JobQueue
from fig.jobs.worker import Worker
from fig.library.scans import ScanTimer
from fig.listenbrainz.client import connect_to_network
from fig.listenbrainz.job import want_all_sending
from fig.providers.service import ProviderService
from fig.radio.directory import Directory
from fig.radio.fetch import Fetcher
from fig.radio.hub import Hub
from fig.security.middleware import install_security
from fig.similar.load import LibraryCache
from fig.smart.defaults import ensure_all_defaults
from fig.stream.transcode import make_transcoder


def create_app(settings: Settings) -> FastAPI:
    """Migrate the database and put the routes together.

    Routes reach shared objects through request.app.state.settings, .db, .providers,
    .listenbrainz, .cover_search, .similar_library, .radio_fetcher, .radio_tries, .radio_hub,
    .radio_directory, and .jobs. The job worker runs from the application's startup to its shutdown.
    """
    db = Database(settings.data_dir / "fig.db")
    migrate(db)
    ensure_all_defaults(db)
    jobs = JobQueue(db)
    want_all_sending(jobs, db, settings)
    worker = Worker(jobs, settings)
    scan_timer = ScanTimer(jobs, settings.scan_interval_minutes)
    transcoder = make_transcoder(settings)
    radio_hub = Hub(lambda address: app.state.radio_fetcher.open(address))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if settings.run_worker:
            worker.start()
            scan_timer.start()
        transcoder.start()
        radio_hub.start()
        try:
            yield
        finally:
            await radio_hub.stop()
            await asyncio.to_thread(transcoder.stop)
            await asyncio.to_thread(worker.stop)
            await asyncio.to_thread(scan_timer.stop)

    # The documentation pages load scripts from other sites, so there are none.
    app = FastAPI(
        title="fig",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.state.db = db
    # ha-deploy starts each release in its own folder. Kept, so that it cannot change later.
    app.state.release_dir = Path.cwd()
    app.state.jobs = jobs
    app.state.transcoder = transcoder
    app.state.providers = ProviderService(db, settings)
    app.state.listenbrainz = connect_to_network(db, settings)
    app.state.cover_search = CoverSearch(app.state.providers)
    app.state.similar_library = LibraryCache()
    app.state.radio_fetcher = Fetcher()
    app.state.radio_tries = asyncio.Semaphore(MOST_TRIES)
    app.state.radio_hub = radio_hub
    app.state.radio_directory = Directory()
    install_error_handlers(app)
    install_security(app, settings)
    for router in load_routers():
        # The MCP service's route is there only when there is a secret to ask it with.
        if router is not mcp.router or settings.mcp_secret is not None:
            app.include_router(router)
    app.router.default = Frontend(settings.web_dir, app.router.default)
    return app


def create_app_from_env() -> FastAPI:
    """For `uvicorn --factory fig.app:create_app_from_env`."""
    return create_app(Settings.from_env())
