"""Amazon S3: upload the rendered mp4 and hand out a presigned GET URL Meta can fetch."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import boto3
from boto3.exceptions import S3UploadFailedError
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from plugins.base import PluginContext, StorageError, StoragePlugin, StoredObject

# SigV4 presigned URLs are capped at 7 days.
MAX_URL_LIFETIME_S = 7 * 24 * 3600


class S3Config(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    aws_access_key_id: str | None = None
    aws_secret_access_key: SecretStr | None = None
    aws_region: str | None = None
    s3_bucket: str | None = None
    s3_prefix: str = "autoreel/"

    @field_validator(
        "aws_access_key_id", "aws_secret_access_key", "aws_region", "s3_bucket", mode="before"
    )
    @classmethod
    def blank_is_unset(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
        return None if value == "" else value


class S3Storage(StoragePlugin):
    name = "s3"
    Config = S3Config
    config: S3Config

    def __init__(self, context: PluginContext, client: Any | None = None) -> None:
        super().__init__(context)
        self._client = client

    def upload(self, local_path: Path, key: str, content_type: str) -> StoredObject:
        """Upload under S3_PREFIX; the returned key includes the prefix."""
        full_key = f"{self.config.s3_prefix}{key}"
        try:
            self.client().upload_file(
                str(local_path), self._bucket(), full_key, ExtraArgs={"ContentType": content_type}
            )
        # upload_file wraps the underlying ClientError in its own exception type.
        except (BotoCoreError, ClientError, S3UploadFailedError) as error:
            raise StorageError(f"S3 upload of {local_path.name} failed: {error}") from error
        return StoredObject(key=full_key, size_bytes=local_path.stat().st_size)

    def fetchable_url(self, key: str, expires_in_s: int) -> str:
        try:
            url: str = self.client().generate_presigned_url(
                "get_object",
                Params={"Bucket": self._bucket(), "Key": key},
                ExpiresIn=min(expires_in_s, MAX_URL_LIFETIME_S),
            )
        except (BotoCoreError, ClientError) as error:
            raise StorageError(f"could not presign s3://{self._bucket()}/{key}: {error}") from error
        return url

    def delete(self, key: str) -> None:
        try:
            self.client().delete_object(Bucket=self._bucket(), Key=key)
        except (BotoCoreError, ClientError) as error:
            raise StorageError(f"S3 delete of {key} failed: {error}") from error

    def client(self) -> Any:
        if self._client is None:
            if self.config.aws_region is None:
                raise StorageError(
                    "AWS_REGION is not set; presigned URLs must name the bucket's region"
                )
            secret = self.config.aws_secret_access_key
            # Explicit keys win; without them boto3 falls back to its usual chain (profile, role).
            self._client = boto3.client(
                "s3",
                region_name=self.config.aws_region,
                aws_access_key_id=self.config.aws_access_key_id,
                aws_secret_access_key=secret.get_secret_value() if secret else None,
                # AWS recommends SigV4 and virtual-hosted addressing for presigned URLs.
                config=BotoConfig(signature_version="s3v4", s3={"addressing_style": "virtual"}),
            )
        return self._client

    def _bucket(self) -> str:
        if self.config.s3_bucket is None:
            raise StorageError("S3_BUCKET is not set")
        return self.config.s3_bucket
