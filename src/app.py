"""Wires the components together. Add or remove features here."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI

from src import __version__

from src.ai import Summarizer, build_summarizer
from src.auth import TokenVerifier
from src.api.routes import router
from src.db.database import Database
from src.notifier import Notifier, build_notifier
from prometheus_client import make_asgi_app

from src import metrics
from src.scheduler import JobScheduler
from src.seed import seed_if_empty
from src.services.alerts import AlertService
from src.services.brief import BriefService
from src.services.energy import EnergyService
from src.services.ingest import IngestService
from src.services.market import MarketService
from src.services.render import Renderer
from src.services.reports import ReportService
from src.services.weather import WeatherService
from src.settings import Settings

log = logging.getLogger(__name__)


@dataclass
class Services:
    settings: Settings
    db: Database
    summarizer: Summarizer
    notifier: Notifier
    ingest: IngestService
    alerts: AlertService
    brief: BriefService
    market: MarketService
    weather: WeatherService
    energy: EnergyService
    reports: ReportService
    verifier: TokenVerifier | None = None
    scheduler: JobScheduler | None = None

    @classmethod
    def build(cls, settings: Settings, summarizer: Summarizer | None = None,
              notifier: Notifier | None = None, market: MarketService | None = None,
              weather: WeatherService | None = None, energy: EnergyService | None = None,
              reports: ReportService | None = None, verifier: TokenVerifier | None = None) -> "Services":
        db = Database(settings.database.url)
        summarizer = summarizer or build_summarizer(settings.ai)
        notifier = notifier or build_notifier(settings.email)
        renderer = Renderer()
        weather = weather or WeatherService()
        return cls(
            settings=settings, db=db, summarizer=summarizer, notifier=notifier,
            ingest=IngestService(db),
            alerts=AlertService(db, summarizer, notifier, settings.ai, renderer,
                                default_alerts=not settings.auth.enabled),
            brief=BriefService(db, summarizer, notifier, settings, renderer, weather),
            market=market or MarketService(),
            weather=weather,
            energy=energy or EnergyService(weather=weather, summarizer=summarizer),
            reports=reports or ReportService(db, summarizer, notifier, settings, renderer,
                                             default_alerts=not settings.auth.enabled),
            verifier=verifier or (TokenVerifier(settings.auth) if settings.auth.enabled else None),
        )


def create_app(settings: Settings, services: Services | None = None) -> FastAPI:
    services = services or Services.build(settings)
    metrics.watch_database(services.db)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.database.migrate_on_startup:
            services.db.migrate()
        seed_if_empty(services.db, settings.seed_file)
        if settings.scheduler.enabled:
            services.scheduler = JobScheduler(
                settings.scheduler, services.ingest, services.alerts, services.brief, services.reports
            )
            services.scheduler.start()
        log.info("Morning Times %s started (summarizer: %s, login: %s)", __version__, services.summarizer.name,
                 "on" if settings.auth.enabled else "off")
        yield
        if services.scheduler:
            services.scheduler.shutdown()

    app = FastAPI(
        title="The Morning Times",
        description="Configurable news aggregator with a daily AI-written morning brief.",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.services = services
    app.include_router(router)
    app.mount("/metrics", make_asgi_app())
    return app
