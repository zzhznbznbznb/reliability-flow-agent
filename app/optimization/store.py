"""JSON-backed storage for optimization jobs and full iteration records."""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.optimization.models import (
    OptimizationIterationRecord,
    OptimizationJobManifest,
)

JOB_ID_PATTERN = r"^opt_[a-f0-9]{12}$"


class OptimizationNotFound(Exception):
    def __init__(self, job_id: str) -> None:
        super().__init__(f"优化任务不存在: {job_id}")
        self.job_id = job_id


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class OptimizationStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _job_dir(self, job_id: str) -> Path:
        if not re.fullmatch(JOB_ID_PATTERN, job_id):
            raise OptimizationNotFound(job_id)
        return self.root / job_id

    def _manifest_path(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "manifest.json"

    def _iteration_path(self, job_id: str, index: int) -> Path:
        if index < 1:
            raise ValueError("iteration index must be >= 1")
        return self._job_dir(job_id) / "iterations" / f"{index:03d}.json"

    def _write_json(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            temp_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(temp_path, path)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)

    def create_job(self, manifest: OptimizationJobManifest) -> None:
        with self._lock:
            directory = self._job_dir(manifest.job_id)
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "iterations").mkdir(parents=True, exist_ok=True)
            self._write_json(
                self._manifest_path(manifest.job_id),
                manifest.model_dump(mode="json"),
            )

    def save_manifest(self, manifest: OptimizationJobManifest) -> None:
        with self._lock:
            manifest.updated_at = _utc_now()
            self._write_json(
                self._manifest_path(manifest.job_id),
                manifest.model_dump(mode="json"),
            )

    def save_iteration(
        self,
        job_id: str,
        record: OptimizationIterationRecord,
    ) -> None:
        with self._lock:
            self._write_json(
                self._iteration_path(job_id, record.iteration_index),
                record.model_dump(mode="json"),
            )

    def get_manifest(self, job_id: str) -> OptimizationJobManifest:
        with self._lock:
            path = self._manifest_path(job_id)
            if not path.is_file():
                raise OptimizationNotFound(job_id)
            return OptimizationJobManifest.model_validate_json(
                path.read_text(encoding="utf-8")
            )

    def get_iteration(
        self, job_id: str, index: int
    ) -> OptimizationIterationRecord:
        with self._lock:
            path = self._iteration_path(job_id, index)
            if not path.is_file():
                raise OptimizationNotFound(f"{job_id}#{index}")
            return OptimizationIterationRecord.model_validate_json(
                path.read_text(encoding="utf-8")
            )

    def iteration_exists(self, job_id: str, index: int) -> bool:
        with self._lock:
            return self._iteration_path(job_id, index).is_file()

    def list_manifests(self) -> list[OptimizationJobManifest]:
        with self._lock:
            result: list[OptimizationJobManifest] = []
            for directory in sorted(self.root.glob("opt_*")):
                if not directory.is_dir():
                    continue
                path = directory / "manifest.json"
                if not path.is_file():
                    continue
                try:
                    result.append(
                        OptimizationJobManifest.model_validate_json(
                            path.read_text(encoding="utf-8")
                        )
                    )
                except Exception:
                    continue
            result.sort(key=lambda item: item.created_at, reverse=True)
            return result

    def mark_interrupted(self) -> int:
        """Mark jobs that were running when the process stopped."""

        marked = 0
        with self._lock:
            for manifest in self.list_manifests():
                if manifest.status not in {"pending", "running"}:
                    continue
                manifest.status = "interrupted"
                manifest.stop_reason = "service_restarted"
                manifest.finished_at = _utc_now()
                self.save_manifest(manifest)
                marked += 1
        return marked


__all__ = [
    "JOB_ID_PATTERN",
    "OptimizationNotFound",
    "OptimizationStore",
]
