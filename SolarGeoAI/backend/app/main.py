"""SolarGeoAI FastAPI application.

Run from the project root:  uvicorn backend.app.main:app --port 8011
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.api.routes import router
from backend.app.api.inventory import router as inventory_router
from backend.app.core.config import get_settings
from backend.app.core.db import migrate
from backend.app.services.buildings import fail_orphaned_jobs

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    migrate()
    n = fail_orphaned_jobs()
    if n:
        logging.getLogger(__name__).warning("marked %d orphaned jobs as failed", n)
    yield


app = FastAPI(title="SolarGeoAI API", version="0.1.0", lifespan=lifespan,
              description="Solar PV detection, energy estimation and rooftop optimization. "
                          "Values that have not been computed are returned as not_available, never as placeholders.")
app.add_middleware(CORSMiddleware, allow_origins=list(get_settings().cors_origins), allow_methods=["*"], allow_headers=["*"])
app.include_router(router)
app.include_router(inventory_router)
