"""Domain error hierarchy for IftyEdits."""

from __future__ import annotations


class IftyEditsError(Exception):
    """Base class for all IftyEdits errors."""


class OriginalProtectionError(IftyEditsError):
    """An operation would modify, overwrite or write inside protected original media."""


class MediaIntegrityError(IftyEditsError):
    """A file's content does not match its expected SHA-256 hash."""


class InvalidSourceError(IftyEditsError):
    """A source path is missing, not a regular file or otherwise unusable."""


class MediaToolError(IftyEditsError):
    """An external media tool (ffmpeg/ffprobe) failed or returned unusable output."""


class ProviderUnavailableError(IftyEditsError):
    """An optional external provider (for example an LLM API) has no usable credentials."""


class PipelineCancelledError(IftyEditsError):
    """The user cancelled a running pipeline between stages."""
