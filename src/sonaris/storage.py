"""Private object storage adapters; no bucket is created or made public here."""
import shutil
from pathlib import Path


class ObjectStore:
    def __init__(self, bucket: str, *, endpoint_url: str | None = None, region_name: str | None = None, access_key: str | None = None, secret_key: str | None = None):
        import boto3
        from botocore.config import Config

        self.bucket = bucket
        self.client = boto3.client("s3", endpoint_url=endpoint_url, region_name=region_name, aws_access_key_id=access_key, aws_secret_access_key=secret_key, config=Config(connect_timeout=10, read_timeout=30, retries={"max_attempts": 3, "mode": "standard"}))

    def upload(self, path: Path, key: str) -> None:
        self.client.upload_file(str(path), self.bucket, key)

    def download(self, key: str, path: Path) -> None:
        self.client.download_file(self.bucket, key, str(path))

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def list_objects(self, prefix: str, *, limit: int, cursor: str | None = None):
        args = {"Bucket": self.bucket, "Prefix": prefix, "MaxKeys": limit}
        if cursor:
            args["ContinuationToken"] = cursor
        page = self.client.list_objects_v2(**args)
        return [(item["Key"], item["LastModified"].timestamp()) for item in page.get("Contents", [])], page.get("NextContinuationToken")

    def list_object_sizes(self, prefix: str, *, limit: int, cursor: str | None = None):
        """List object keys and their stored byte sizes without downloading objects."""
        args = {"Bucket": self.bucket, "Prefix": prefix, "MaxKeys": limit}
        if cursor:
            args["ContinuationToken"] = cursor
        page = self.client.list_objects_v2(**args)
        return [(item["Key"], item["Size"]) for item in page.get("Contents", [])], page.get("NextContinuationToken")


class LocalObjectStore:
    """Disk-backed adapter for isolated local use and tests."""
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValueError("invalid object key")
        return path

    def upload(self, path: Path, key: str) -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Replace atomically so an interrupted upload cannot leave a partial object.
        import os
        import tempfile
        fd, name = tempfile.mkstemp(dir=target.parent, prefix=".upload-")
        try:
            with os.fdopen(fd, "wb") as out, Path(path).open("rb") as source:
                shutil.copyfileobj(source, out)
            os.replace(name, target)
        finally:
            Path(name).unlink(missing_ok=True)

    def download(self, key: str, path: Path) -> None:
        shutil.copyfile(self._path(key), path)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def list_objects(self, prefix: str, *, limit: int, cursor: str | None = None):
        if limit <= 0:
            raise ValueError("limit must be positive")
        entries = sorted((str(path.relative_to(self.root)), path) for path in self.root.rglob("*") if path.is_file() and str(path.relative_to(self.root)).startswith(prefix))
        selected = [(key, path) for key, path in entries if cursor is None or key > cursor][:limit + 1]
        next_cursor = selected[limit - 1][0] if len(selected) > limit else None
        return [(key, path.stat().st_mtime) for key, path in selected[:limit]], next_cursor

    def list_object_sizes(self, prefix: str, *, limit: int, cursor: str | None = None):
        if limit <= 0:
            raise ValueError("limit must be positive")
        entries = sorted((str(path.relative_to(self.root)), path) for path in self.root.rglob("*") if path.is_file() and str(path.relative_to(self.root)).startswith(prefix))
        selected = [(key, path) for key, path in entries if cursor is None or key > cursor][:limit + 1]
        next_cursor = selected[limit - 1][0] if len(selected) > limit else None
        return [(key, path.stat().st_size) for key, path in selected[:limit]], next_cursor
