from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "development"
    log_level: str = "INFO"
    database_url: str = "postgresql+psycopg://poc:poc_dev_password@db:5432/poc"
    # NoDecode: accept a plain comma-separated env string; the validator below splits it.
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:5173"])

    # Uploads
    upload_dir: Path = Path("/data/uploads")
    max_upload_mb: int = 20
    max_image_pixels: int = 60_000_000  # decompression-bomb guard

    # OCR
    ocr_device: str = "cpu"
    ocr_enable_mkldnn: bool = False  # oneDNN currently crashes Paddle 3.x CPU inference
    ocr_cpu_threads: int = 8
    ocr_det_model: str = "PP-OCRv5_server_det"
    ocr_rec_model: str = "PP-OCRv5_server_rec"
    # Handwriting is irregular: lower box threshold + larger unclip keeps loose strokes together.
    ocr_det_thresh: float = 0.25
    ocr_det_box_thresh: float = 0.45
    ocr_det_unclip_ratio: float = 2.0
    ocr_max_side: int = 4000  # longest image side fed to the pipeline
    ocr_min_confidence: float = 0.80  # below -> needs_review
    ocr_max_writers: int = 6
    ocr_min_lines_for_clustering: int = 4
    ocr_writer_silhouette_min: float = 0.20

    # Worker
    worker_poll_interval: float = 2.0
    worker_max_attempts: int = 3
    worker_stale_lock_seconds: int = 900

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str) and not v.strip().startswith("["):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
