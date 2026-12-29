"""Private object storage adapters; no bucket is created or made public here."""
import shutil
from pathlib import Path
from stat import S_ISREG


class ObjectStore:
    def __init__(self, bucket: str, *, endpoint_url: str | None = None, region_name: str | None = None, access_key: str | None = None, secret_key: str | None = None):
        import boto3
        from botocore.config import Config

        self.bucket = bucket
        self.client = boto3.client("s3", endpoint_url=endpoint_url, region_name=region_name, aws_access_key_id=access_key, aws_secret_access_key=secret_key, config=Config(connect_timeout=10, read_timeout=30, retries={"max_attempts": 3, "mode": "standard"}))

    def upload(self, path: Path, key: str) -> None:
        self.client.upload_file(str(path), self.bucket, key)

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise
        return True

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

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def download(self, key: str, path: Path) -> None:
        shutil.copyfile(self._path(key), path)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def _list_local(self, prefix: str, *, limit: int, cursor: str | None, sizes: bool):
        if limit <= 0:
            raise ValueError("limit must be positive")
        entries = []
        for path in self.root.rglob("*"):
            key = str(path.relative_to(self.root))
            if not key.startswith(prefix) or (cursor is not None and key <= cursor):
                continue
            # Atomic uploads are not published catalogue objects or part of its quota.
            if sizes and path.name.startswith(".upload-"):
                continue
            try:
                metadata = path.lstat()
            except FileNotFoundError:
                continue  # A concurrent upload or deletion moved it after enumeration.
            if S_ISREG(metadata.st_mode):
                entries.append((key, metadata.st_size if sizes else metadata.st_mtime))
        entries.sort()
        next_cursor = entries[limit - 1][0] if len(entries) > limit else None
        return entries[:limit], next_cursor

    def list_objects(self, prefix: str, *, limit: int, cursor: str | None = None):
        return self._list_local(prefix, limit=limit, cursor=cursor, sizes=False)

    def list_object_sizes(self, prefix: str, *, limit: int, cursor: str | None = None):
        return self._list_local(prefix, limit=limit, cursor=cursor, sizes=True)
