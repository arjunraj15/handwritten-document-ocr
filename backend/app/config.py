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
    # Routing sheets (POC 1): map OCR text into form cells and re-read each cell on its own.
    routing_extraction_enabled: bool = True

    # Extraction engine for new uploads: "ocr" (PaddleOCR + cell re-read) or "vlm" (local
    # vision-language model). Can be chosen per upload; this is the default.
    extraction_engine: str = "ocr"
    # VLM workflow: an Ollama server on this machine (never a hosted service).
    vlm_base_url: str = "http://localhost:11434"
    vlm_model: str = "qwen3-vl:4b-instruct-q4_K_M"  # default VLM
    # VLMs the user can pick between (Ollama model names), comma-separated in the env var.
    vlm_models: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["qwen3-vl:4b-instruct-q4_K_M"]
    )
    vlm_max_side: int = 1800  # page is downscaled to this before sending; ~32 px per image token
    vlm_num_ctx: int = 4096  # a page is ~2.5k image+prompt tokens + ~0.6k output; keeps the model fully on an 8 GB GPU
    vlm_timeout_s: float = 240.0
    vlm_keep_alive: str = "30m"  # how long Ollama keeps the model in GPU memory between pages
    # Phase 6 intake: the watched folder the source application drops scans into (None = not set up).
    intake_dir: Path | None = None
    # POC 2 intake: where customer PO scans are dropped, the named reviewers for PO decisions, and the manual baseline.
    po_intake_dir: Path | None = None
    po_reviewers: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["Order Reviewer"])
    baseline_minutes_per_po: float = 10.0
    intake_move_files: bool = False  # move each file to processed/ or failed/ after a sync (default: read only)
    # Phase 6 metrics: minutes a person spends reconciling one sheet by hand. A placeholder until the
    # client's measured baseline is agreed (Phase 0); the dashboard labels it as an assumption.
    baseline_minutes_per_sheet: float = 12.0
    # Phase 5 reviewers: a simple named list until SSO is decided (Phase 0). Comma-separated in the env var.
    reviewers: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["Billing Reviewer"])
    vlm_confidence: float = 0.9  # VLMs give no calibrated score; values it marks unclear get 0.5

    # Review step, both POCs: raise AMBIGUOUS_CHARACTER findings (a character that can be read two ways,
    # e.g. 12O / l.7 / PN-7l) for a reviewer to resolve. Off by default: the value as read is used and
    # no finding is created. Existing results change on the next reconcile / match run.
    ambiguous_character_review_enabled: bool = False

    # Worker
    worker_poll_interval: float = 2.0
    worker_max_attempts: int = 3
    worker_stale_lock_seconds: int = 900

    @field_validator("vlm_models", "reviewers", "po_reviewers", mode="before")
    @classmethod
    def _split_models(cls, v):
        if isinstance(v, str) and not v.strip().startswith("["):
            return [m.strip() for m in v.split(",") if m.strip()]
        return v

    @property
    def vlm_choices(self) -> list[str]:
        """Selectable VLMs, default first, no duplicates."""
        return list(dict.fromkeys([self.vlm_model, *self.vlm_models]))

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
