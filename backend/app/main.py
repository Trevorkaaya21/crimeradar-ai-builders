"""CrimeRadar API (FastAPI). Run from the repo root:

    .venv/bin/uvicorn --app-dir backend app.main:app --reload
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import alerts_store, config, data_download, data_refresh, outlook_store, privacy
from .routers import alerts, assistant, data, hazard, hazard_zones, outlook, ready_check, reports, routes, safe_places, simulate

privacy.install()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Load the alerts and outlook snapshots; start their refreshers unless CRIMERADAR_OFFLINE is set.
    # The daily crime-data refresh runs only when CRIMERADAR_AUTO_REFRESH=1 (the hosted image).
    # Free hosting: fetch the newest data from the GitHub Release before answering (no-op locally).
    downloader = data_download.start()
    refresher = alerts_store.start()
    outlook_refresher = outlook_store.start()
    data_refresher = data_refresh.start()
    try:
        yield
    finally:
        await data_refresh.stop(data_refresher)
        await data_download.stop(downloader)
        await outlook_store.stop(outlook_refresher)
        await alerts_store.stop(refresher)


app = FastAPI(
    title="CrimeRadar API",
    version="0.1.0",
    description="Route scoring, parking search, the trip assistant, alerts, survival guidance and a disaster simulator for Seattle.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.cors_origins(),
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
app.include_router(routes.router, prefix="/api")
app.include_router(assistant.router, prefix="/api")
app.include_router(safe_places.router, prefix="/api")
app.include_router(hazard_zones.router, prefix="/api")
app.include_router(simulate.router, prefix="/api")


@app.get("/api/health", tags=["meta"])
def health() -> dict:
    exports = config.app_exports()
    return {
        "status": "ok",
        "crimeData": (exports / "incidents.parquet").exists(),
        "backendData": config.backend_data().exists(),
    }


app.include_router(alerts.router, prefix="/api")
app.include_router(hazard.router, prefix="/api")
app.include_router(outlook.router, prefix="/api")
app.include_router(data.router, prefix="/api")
app.include_router(ready_check.router, prefix="/api")
app.include_router(reports.router, prefix="/api")
