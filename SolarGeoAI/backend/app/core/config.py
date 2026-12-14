"""Configuration from environment variables / `.env` (never exposed to the frontend)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


_load_dotenv(PROJECT_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    database_url: str
    data_dir: Path
    user_agent: str
    max_aoi_km2: float
    max_aoi_vertices: int
    cors_origins: tuple[str, ...]


def get_settings() -> Settings:
    return Settings(
        database_url=os.environ["DATABASE_URL"],
        data_dir=Path(os.environ.get("SGAI_DATA", "C:/sgai/data")),
        user_agent=os.environ.get("HTTP_USER_AGENT", "SolarGeoAI/0.1"),
        max_aoi_km2=float(os.environ.get("MAX_AOI_KM2", "25")),
        max_aoi_vertices=int(os.environ.get("MAX_AOI_VERTICES", "500")),
        cors_origins=tuple(
            os.environ.get("CORS_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173").split(",")
        ),
    )
