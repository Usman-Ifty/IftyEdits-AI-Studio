"""Application settings from environment variables and an optional ``.env`` file.

Precedence: process environment > ``.env`` > defaults. Relative paths resolve
against the project home: ``IFTYEDITS_HOME`` if set, otherwise the working directory.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
EncoderPreference = Literal["auto", "h264_videotoolbox", "libx264"]
ComputeType = Literal["int8", "int8_float32", "float32"]

DEFAULT_VIDEO_EXTENSIONS = (
    ".mp4",
    ".m4v",
    ".mov",
    ".mkv",
    ".webm",
    ".avi",
    ".mts",
    ".m2ts",
    ".mxf",
)


def project_home() -> Path:
    """Directory that relative paths and ``.env`` resolve against."""
    home = os.environ.get("IFTYEDITS_HOME")
    return Path(home).expanduser().resolve() if home else Path.cwd().resolve()


class Settings(BaseSettings):
    """Resolved application paths and options. Immutable."""

    model_config = SettingsConfigDict(
        env_prefix="IFTYEDITS_",
        env_file=None,
        extra="ignore",
        frozen=True,
        populate_by_name=True,
    )

    data_dir: Path = Path("data")
    models_dir: Path = Path("models")
    log_level: LogLevel = "INFO"
    ffprobe_path: str = "ffprobe"
    probe_timeout_s: float = 60.0
    ffmpeg_path: str = "ffmpeg"
    ffmpeg_timeout_s: float = Field(default=24 * 3600.0, gt=0)
    proxy_encoder: EncoderPreference = "auto"
    export_encoder: EncoderPreference = "auto"
    face_framing: bool = True
    """Follow faces with the vertical crop when the face model is installed."""
    min_free_bytes: int = 2 * 1024**3
    transcription_model: str = "small"
    translation_model: str = "small"
    """Model for English captions. It must be able to translate: the turbo models cannot."""
    transcription_language: str = "auto"
    transcription_compute_type: ComputeType = "int8"
    transcription_cpu_threads: int = Field(default=0, ge=0, le=64)
    transcription_beam_size: int = Field(default=5, ge=1, le=10)
    transcription_vad: bool = True
    transcription_word_timestamps: bool = True
    transcription_timeout_s: float = Field(default=48 * 3600.0, gt=0)
    clip_min_s: float = Field(default=15.0, gt=0, le=600)
    clip_target_s: float = Field(default=40.0, gt=0, le=600)
    clip_max_s: float = Field(default=60.0, gt=0, le=600)
    clip_max_candidates: int = Field(default=120, ge=1, le=200)
    url_max_duration_s: float = Field(default=0.0, ge=0)
    """Longest linked video downloaded whole (0 = no limit)."""
    url_download_timeout_s: float = Field(default=12 * 3600.0, gt=0)
    """Safety stop for one download that hangs (one part of a long video is one download)."""
    url_max_filesize_mb: int = Field(default=0, ge=0)
    """Largest file one download may be, in MB (0 = no limit)."""
    highlights_above_s: float = Field(default=3600.0, ge=600)
    """A linked video longer than this is not downloaded whole: only its best parts are."""
    highlight_parts: int = Field(default=16, ge=2, le=60)
    """Fewest parts taken from a long video. Longer videos get more, up to the maximum."""
    highlight_parts_max: int = Field(default=48, ge=2, le=200)
    highlight_part_s: float = Field(default=150.0, ge=60, le=600)
    url_max_stream_s: float = Field(default=0.0, ge=0)
    """Longest linked video accepted when only its best parts are downloaded (0 = no
    limit)."""
    clip_max_overlap: float = Field(default=0.5, ge=0, le=1)
    clip_scene_threshold: float = Field(default=0.3, ge=0.05, le=0.95)
    clip_use_audio: bool = True
    clip_use_scenes: bool = True
    llm_base_url: str = "http://127.0.0.1:11434/v1"
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_fallback_models: str = ""
    """Comma-separated models of the same service, asked in order when ``llm_model`` is out of
    its allowance, rate limited or busy."""
    image_api_key: SecretStr = SecretStr("")
    """A Gemini key whose project has billing, used only for thumbnail pictures. Empty keeps
    paid pictures off."""
    image_model: str = "gemini-nano-banana-2.1"
    image_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    image_timeout_s: float = Field(default=180.0, gt=0, le=600)
    video_api_key: SecretStr = SecretStr("")
    """Key for the model that watches clips; empty uses ``llm_api_key`` when that is Gemini's."""
    video_models: str = ""
    """Comma-separated models that watch clips; empty uses the text models."""
    video_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    video_timeout_s: float = Field(default=300.0, gt=0, le=900)
    llm_timeout_s: float = Field(default=180.0, gt=0, le=3600)
    llm_max_transcript_chars: int = Field(default=12000, ge=500, le=200000)
    # Phase 6.10: Claude (Anthropic Messages API) and provider choice. The key is read from the
    # environment only (ANTHROPIC_API_KEY) and is never stored or shown.
    channel_profile: str = (
        "IftyEdits: YouTube Shorts of podcast highlights, creator and streamer moments, "
        "gaming, challenges, entertainment and motivation."
    )
    """Told to the AI model so picks and upload text fit the channel."""
    metadata_language: str = "English"
    """Language of AI-written titles, descriptions, hashtags and tags."""
    ai_provider: Literal["claude", "ollama", "hybrid"] = "ollama"
    anthropic_api_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("ANTHROPIC_API_KEY", "IFTYEDITS_ANTHROPIC_API_KEY"),
    )
    trash_dir: Path | None = None
    """Folder deleted videos and Shorts are moved to (default: the Trash)."""
    youtube_client_secrets: Path | None = None
    """OAuth client JSON downloaded from Google Cloud (Desktop app type). Optional."""
    youtube_token_path: Path | None = None
    """Where the sign-in token is kept; default ``~/.config/iftyedits/youtube_token.json``."""
    youtube_channel_id: str = Field(default="", pattern=r"^(UC[A-Za-z0-9_-]{22})?$")
    """The only channel uploads may go to (empty = whichever channel is signed in)."""
    youtube_private_only: bool = False
    """Refuse every upload that is not Private or that carries a publish time (test safety)."""
    tiktok_handle: str = Field(default="", pattern=r"^(@[A-Za-z0-9_.]{2,24})?$")
    """Your TikTok name, such as ``@name``; shown on the Upload page so you post to it."""
    youtube_chunk_mb: int = Field(default=8, ge=1, le=64)
    youtube_api_base: str = "https://www.googleapis.com/youtube/v3"
    youtube_upload_base: str = "https://www.googleapis.com/upload/youtube/v3"
    youtube_analytics_base: str = "https://youtubeanalytics.googleapis.com/v2"
    """Only for local test stubs: must be a Google HTTPS address or http on this computer."""
    youtube_daily_upload_limit: int = Field(default=5, ge=0)
    """Soft limit on uploads started per day in this studio (0 = no limit)."""
    anthropic_base_url: str = "https://api.anthropic.com"
    claude_model: str = "claude-opus-5-5"
    claude_timeout_s: float = Field(default=300.0, gt=0, le=3600)
    ai_max_retries: int = Field(default=2, ge=0, le=5)
    ai_max_output_tokens: int = Field(default=16000, ge=256, le=32000)
    ai_monthly_budget_usd: float = Field(default=0.0, ge=0)
    ai_monthly_token_limit: int = Field(default=0, ge=0)
    ai_budget_hard: bool = False
    claude_price_input_per_mtok: float | None = Field(default=None, ge=0)
    claude_price_output_per_mtok: float | None = Field(default=None, ge=0)
    video_extensions: Annotated[tuple[str, ...], NoDecode] = DEFAULT_VIDEO_EXTENSIONS
    timezone: str = "UTC"
    """IANA zone (e.g. ``Asia/Karachi``) that decides when the daily queue's day starts."""

    @field_validator("timezone")
    @classmethod
    def _tidy_timezone(cls, value: str) -> str:
        # An unknown name must not stop the app from starting: days fall back to UTC and the
        # pages show ``clock.timezone_problem``. Saving a bad name in Settings is still refused.
        return value.strip() or "UTC"

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("transcription_language", mode="before")
    @classmethod
    def _check_language(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip().lower() or "auto"
            if value != "auto" and not (
                value.isascii() and value.isalpha() and 2 <= len(value) <= 3
            ):
                raise ValueError("transcription_language must be 'auto' or a code such as 'en'")
        return value

    @model_validator(mode="after")
    def _check_clip_durations(self) -> Settings:
        if not self.clip_min_s <= self.clip_target_s <= self.clip_max_s:
            raise ValueError(
                "clip durations must satisfy clip_min_s <= clip_target_s <= clip_max_s"
            )
        return self

    @field_validator("video_extensions", mode="before")
    @classmethod
    def _split_extensions(cls, value: object) -> object:
        if isinstance(value, str):
            value = [part for part in value.split(",") if part.strip()]
        if isinstance(value, list | tuple):
            items = [str(v).strip().lower() for v in value]
            return tuple(v if v.startswith(".") else f".{v}" for v in items)
        return value

    @field_validator("trash_dir", mode="before")
    @classmethod
    def _check_trash_dir(cls, value: object) -> object:
        # an empty value must not become "." and move deleted files into the working folder
        if value is None or not str(value).strip():
            return None
        path = Path(str(value).strip()).expanduser()
        if not path.is_absolute():
            raise ValueError("trash_dir must be a full path")
        return path

    @property
    def trash_path(self) -> Path:
        """Where deleted files go: the Mac's Trash unless ``trash_dir`` names another folder."""
        return self.trash_dir or Path.home() / ".Trash"

    @property
    def originals_dir(self) -> Path:
        """Read-only vault of imported original media."""
        return self.data_dir / "originals"

    @property
    def staging_dir(self) -> Path:
        """In-progress import copies. Same filesystem as the vault, outside it."""
        return self.data_dir / "staging"

    @property
    def derived_dir(self) -> Path:
        """Generated intermediate files (audio, proxies, clips)."""
        return self.data_dir / "derived"

    @property
    def exports_dir(self) -> Path:
        """Finished, publishable output."""
        return self.data_dir / "exports"

    @property
    def db_path(self) -> Path:
        """SQLite database file."""
        return self.data_dir / "db" / "iftyedits.sqlite"

    @property
    def output_roots(self) -> tuple[Path, ...]:
        """Directories where generated files may be written."""
        return (self.derived_dir, self.exports_dir)

    @classmethod
    def from_env(
        cls, environ: Mapping[str, str] | None = None, base_dir: Path | None = None
    ) -> Settings:
        """Build settings and resolve relative paths against ``base_dir``.

        With ``environ=None`` the process environment and ``<base_dir>/.env`` are read.
        With an explicit mapping only that mapping is used (no ``.env``), which keeps
        tests hermetic.
        """
        base = (base_dir or project_home()).resolve()
        if environ is None:
            loaded = cls(_env_file=base / ".env")
        else:
            prefix = cls.model_config.get("env_prefix", "")
            values = {
                name: environ[f"{prefix}{name}".upper()]
                for name in cls.model_fields
                if f"{prefix}{name}".upper() in environ
            }
            for name in ("ANTHROPIC_API_KEY", "IFTYEDITS_ANTHROPIC_API_KEY"):
                if name in environ:
                    values["anthropic_api_key"] = environ[name]
                    break
            loaded = cls.model_validate(values)
        return loaded.model_copy(
            update={
                "data_dir": _resolve(loaded.data_dir, base),
                "models_dir": _resolve(loaded.models_dir, base),
            }
        )


def _resolve(value: Path, base_dir: Path) -> Path:
    path = value.expanduser()
    return (path if path.is_absolute() else base_dir / path).resolve()
