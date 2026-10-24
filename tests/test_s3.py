from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, urlparse

import boto3
import pytest
from moto import mock_aws

from autoreel.settings import load_settings
from plugins.base import PluginContext, StorageError
from plugins.storage.s3.plugin import S3Storage

BUCKET = "reels-test"


@pytest.fixture
def storage(project_root: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("S3_BUCKET", BUCKET)
    monkeypatch.setenv("S3_PREFIX", "autoreel/")
    with mock_aws():
        boto3.client("s3", region_name="ap-south-1").create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ap-south-1"}
        )
        settings = load_settings(project_root)
        yield S3Storage(PluginContext(dry_run=False, paths=settings.paths, app=settings.app))


def test_upload_puts_the_file_under_the_prefix(storage: S3Storage, tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    video.write_bytes(b"fake mp4 bytes")
    stored = storage.upload(video, "2026-10-26-n-plus-one/reel.mp4", "video/mp4")

    assert stored.key == "autoreel/2026-10-26-n-plus-one/reel.mp4"
    assert stored.size_bytes == 14
    head = boto3.client("s3", region_name="ap-south-1").head_object(Bucket=BUCKET, Key=stored.key)
    assert head["ContentType"] == "video/mp4"


def test_presigned_url_is_sigv4_regional_and_time_limited(storage: S3Storage) -> None:
    url = urlparse(storage.fetchable_url("autoreel/x/reel.mp4", 3600))
    query = parse_qs(url.query)
    assert url.netloc == f"{BUCKET}.s3.ap-south-1.amazonaws.com"
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert query["X-Amz-Expires"] == ["3600"]


def test_url_lifetime_is_capped_at_seven_days(storage: S3Storage) -> None:
    query = parse_qs(urlparse(storage.fetchable_url("k", 30 * 86400)).query)
    assert query["X-Amz-Expires"] == [str(7 * 86400)]


def test_delete_removes_the_object(storage: S3Storage, tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    video.write_bytes(b"x")
    key = storage.upload(video, "r/reel.mp4", "video/mp4").key
    storage.delete(key)
    listing = boto3.client("s3", region_name="ap-south-1").list_objects_v2(Bucket=BUCKET)
    assert listing.get("KeyCount", 0) == 0


def test_missing_bucket_is_a_storage_error(storage: S3Storage, tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    video.write_bytes(b"x")
    storage.config = storage.config.model_copy(update={"s3_bucket": "does-not-exist"})
    with pytest.raises(StorageError, match="upload of reel.mp4 failed"):
        storage.upload(video, "r/reel.mp4", "video/mp4")


def test_missing_region_is_explained(project_root: Path) -> None:
    settings = load_settings(project_root)
    plugin = S3Storage(PluginContext(dry_run=False, paths=settings.paths, app=settings.app))
    with pytest.raises(StorageError, match="AWS_REGION is not set"):
        plugin.fetchable_url("k", 60)
