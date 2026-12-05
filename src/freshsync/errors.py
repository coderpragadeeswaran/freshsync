"""Exception hierarchy. Every error a user can cause has a clear, actionable message."""
from __future__ import annotations


class FreshSyncError(Exception):
    """Base class for all expected (user-facing) errors."""

    exit_code = 1


class ConfigError(FreshSyncError):
    """A configuration file is missing or invalid."""

    exit_code = 2


class InputFileError(FreshSyncError):
    """An input workbook is missing, unreadable, has the wrong sheet or missing columns."""

    exit_code = 2


class IntegrityError(FreshSyncError):
    """The post-write integrity check found a change outside the allowed cells."""

    exit_code = 3


class ReviewError(FreshSyncError):
    """A review workbook cannot be applied."""

    exit_code = 4
