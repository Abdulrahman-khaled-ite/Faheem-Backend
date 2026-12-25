"""Standalone idempotent Google Drive operator package for Faheem folder provisioning and uploads."""

from .client import DriveOperator, DriveOpsError
from .curriculum import (
    COURSE_SUBFOLDERS,
    CURRICULUM,
    MARKS_CYCLES,
    build_folder_paths,
    load_curriculum,
    normalize_arabic_folder,
)

__all__ = [
    "COURSE_SUBFOLDERS",
    "CURRICULUM",
    "DriveOperator",
    "DriveOpsError",
    "MARKS_CYCLES",
    "build_folder_paths",
    "load_curriculum",
    "normalize_arabic_folder",
]
