"""桌面應用層（pywebview）。"""
from __future__ import annotations

from .api import Api, friendly_error
from .jobs import JobManager, stage_label

__all__ = ["Api", "friendly_error", "JobManager", "stage_label"]
