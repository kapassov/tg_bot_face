from __future__ import annotations

import shutil
from pathlib import Path

from app.core.config import settings


class LocalStorage:
    def __init__(self) -> None:
        self.root = settings.storage_root()
        self.root.mkdir(parents=True, exist_ok=True)

    def abs_path(self, relative_path: str) -> str:
        return str((self.root / relative_path).resolve())

    def save_bytes(self, relative_path: str, data: bytes) -> str:
        target = self.root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return relative_path

    def copy_file(self, source_path: str, relative_path: str) -> str:
        target = self.root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_path, target)
        return relative_path

    def public_url(self, relative_path: str, *, signed: bool = True, ttl_seconds: int = 24 * 3600) -> str:
        """Return a URL to the stored file.

        With signed=True (default) returns a signed, time-limited URL. Used for
        public report HTML so visitors never get a raw, guessable path.
        With signed=False returns the bare /api/storage/<path> URL which only
        admins (JWT) can resolve — useful for the admin dashboard.
        """
        if signed:
            # Imported lazily so storage module stays import-safe before settings.
            from app.storage.signed import sign_storage_path

            return sign_storage_path(relative_path, ttl_seconds=ttl_seconds)
        return f"{settings.backend_url.rstrip('/')}/api/storage/{relative_path.lstrip('/')}"


local_storage = LocalStorage()

