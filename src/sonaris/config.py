"""Environment configuration. Defaults are for loopback-only local development."""

from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    database_url: str = "postgresql+psycopg://sonaris:sonaris@127.0.0.1:5432/sonaris"
    s3_endpoint_url: str | None = "http://127.0.0.1:9000"
    s3_bucket: str = "sonaris-private"
    s3_region: str = "us-east-1"
    s3_access_key: str | None = "sonaris-local"
    s3_secret_key: str | None = "sonaris-local-secret"
    job_ttl_seconds: int = 3600
    max_upload_bytes: int = 100 * 1024 * 1024
    max_duration_seconds: int = 900
    separator: str | None = None
    demucs_device: str = "cpu"

    def __post_init__(self) -> None:
        for name in ("job_ttl_seconds", "max_upload_bytes", "max_duration_seconds"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if self.separator not in (None, "demucs"):
            raise ValueError("SONARIS_SEPARATOR must be 'demucs' or unset")
        if not self.demucs_device:
            raise ValueError("SONARIS_DEMUCS_DEVICE must not be empty")

    @classmethod
    def from_env(cls) -> "Settings":
        defaults = cls()
        def value(name: str, default: str | None) -> str | None:
            return os.environ.get("SONARIS_" + name, default) or None

        return cls(
            database_url=value("DATABASE_URL", defaults.database_url),
            s3_endpoint_url=value("S3_ENDPOINT_URL", defaults.s3_endpoint_url),
            s3_bucket=value("S3_BUCKET", defaults.s3_bucket),
            s3_region=value("S3_REGION", defaults.s3_region),
            s3_access_key=value("S3_ACCESS_KEY", defaults.s3_access_key),
            s3_secret_key=value("S3_SECRET_KEY", defaults.s3_secret_key),
            job_ttl_seconds=int(os.getenv("SONARIS_JOB_TTL_SECONDS", str(defaults.job_ttl_seconds))),
            max_upload_bytes=int(os.getenv("SONARIS_MAX_UPLOAD_BYTES", str(defaults.max_upload_bytes))),
            max_duration_seconds=int(os.getenv("SONARIS_MAX_DURATION_SECONDS", str(defaults.max_duration_seconds))),
            separator=value("SEPARATOR", defaults.separator),
            demucs_device=os.getenv("SONARIS_DEMUCS_DEVICE", defaults.demucs_device),
        )
