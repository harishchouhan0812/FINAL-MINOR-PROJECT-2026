"""Pluggable object storage adapter (local disk for dev, S3/R2-compatible for prod)."""

from __future__ import annotations

import logging
from pathlib import Path

from app.core.config import get_reports_dir, get_settings, get_uploads_dir

logger = logging.getLogger(__name__)


class StorageService:
    def __init__(self) -> None:
        self.settings = get_settings()

    @property
    def uses_s3(self) -> bool:
        return (
            self.settings.storage_backend.lower() == "s3"
            and bool(self.settings.s3_bucket.strip())
            and bool(self.settings.s3_access_key.strip())
        )

    def _s3_client(self):
        import boto3  # type: ignore[import-not-found]

        kwargs: dict = {
            "aws_access_key_id": self.settings.s3_access_key,
            "aws_secret_access_key": self.settings.s3_secret_key,
            "region_name": self.settings.s3_region or "auto",
        }
        if self.settings.s3_endpoint_url.strip():
            kwargs["endpoint_url"] = self.settings.s3_endpoint_url.strip()
        return boto3.client("s3", **kwargs)

    def save_profile_picture(self, filename: str, data: bytes, content_type: str = "image/webp") -> str:
        if self.uses_s3:
            key = f"profile_pictures/{filename}"
            client = self._s3_client()
            client.put_object(Bucket=self.settings.s3_bucket, Key=key, Body=data, ContentType=content_type)
            return f"s3://{key}"
        path = get_uploads_dir() / "profile_pictures" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return f"/uploads/profile_pictures/{filename}"

    def delete_profile_picture(self, stored_url: str | None) -> None:
        if not stored_url:
            return
        if stored_url.startswith("s3://") and self.uses_s3:
            key = stored_url[len("s3://") :]
            try:
                self._s3_client().delete_object(Bucket=self.settings.s3_bucket, Key=key)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to delete S3 profile picture %s: %s", key, exc.__class__.__name__)
            return
        upload_dir = (get_uploads_dir() / "profile_pictures").resolve()
        old_path = (upload_dir / Path(stored_url).name).resolve()
        if old_path.parent == upload_dir and old_path.exists():
            old_path.unlink()

    def save_report_pdf(self, filename: str, data: bytes) -> str:
        if self.uses_s3:
            key = f"reports/{filename}"
            self._s3_client().put_object(Bucket=self.settings.s3_bucket, Key=key, Body=data, ContentType="application/pdf")
            return f"s3://{key}"
        path = get_reports_dir() / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return str(path)

    def read_report_pdf(self, stored_path: str) -> bytes | None:
        if stored_path.startswith("s3://") and self.uses_s3:
            key = stored_path[len("s3://") :]
            try:
                obj = self._s3_client().get_object(Bucket=self.settings.s3_bucket, Key=key)
                return obj["Body"].read()
            except Exception:  # noqa: BLE001
                return None
        path = Path(stored_path)
        if not path.exists():
            return None
        return path.read_bytes()


def get_storage() -> StorageService:
    return StorageService()
