import hashlib
import json
import os
import secrets
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class R2Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    account_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    bucket: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")


class Settings(BaseModel):
    """File-based single-owner configuration; secrets may be overridden by environment."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    public_base_url: str = "http://127.0.0.1:8765"
    redirect_uri: str | None = None
    client_id: str = "dots-bridge"
    owner_user_id: str = "owner"
    inbox_channel: str = Field(
        default="default", min_length=1, max_length=128, pattern=r"^[\w.-]+$"
    )
    owner_key: str = Field(min_length=32, repr=False)
    api_key: str = Field(default="", pattern=r"^(?:.{32,})?$", repr=False)
    host_mcp_token_sha256: str | None = Field(
        default=None, pattern=r"^(?:[0-9a-f]{64})?$", repr=False
    )
    storage_key: str = Field(repr=False)
    db_path: Path = Path("data/bridge.sqlite3")
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535, strict=True)
    webhook_proxy_url: str | None = None
    r2: R2Settings | None = None
    subscription_ttl_seconds: int = Field(default=86400, ge=1, le=604800, strict=True)
    reply_timeout_seconds: int = Field(default=3600, ge=1, le=604800, strict=True)
    max_delivery_attempts: int = Field(default=5, ge=1, le=20, strict=True)
    retry_base_seconds: float = Field(default=1.0, gt=0, le=3600)
    worker_interval_seconds: float = Field(default=0.5, gt=0, le=60)

    @field_validator("public_base_url")
    @classmethod
    def public_origin(cls, value: str) -> str:
        value = value.rstrip("/")
        parsed = urlsplit(value)
        local = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not parsed.hostname
            or (parsed.scheme != "https" and not local)
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
            or any(c.isspace() for c in value)
        ):
            raise ValueError("public_base_url must be an HTTPS origin (HTTP only on loopback)")
        _ = parsed.port
        return value

    @field_validator("redirect_uri", mode="before")
    @classmethod
    def empty_redirect(cls, value):
        return value or None

    @field_validator("webhook_proxy_url")
    @classmethod
    def local_webhook_proxy(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        if (
            parsed.scheme != "socks5"
            or parsed.hostname not in {"127.0.0.1", "::1"}
            or not parsed.port
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("webhook_proxy_url must be a loopback socks5 URL with a port")
        return value

    @field_validator("storage_key")
    @classmethod
    def valid_storage_key(cls, value: str) -> str:
        Fernet(value.encode())
        return value

    @field_validator("owner_user_id", "client_id")
    @classmethod
    def nonempty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("value must not be empty")
        return value

    @model_validator(mode="after")
    def distinct_keys(self):
        if self.owner_key == self.api_key:
            raise ValueError("Use separate owner_key and api_key values")
        if self.host_mcp_token_sha256 in {
            hashlib.sha256(key.encode()).hexdigest() for key in (self.owner_key, self.api_key)
        }:
            raise ValueError("Use a separate token for the host MCP endpoint")
        return self

    @classmethod
    def from_file(cls, path: str | Path = "bridge.toml") -> "Settings":
        path = Path(path).expanduser().resolve()
        with path.open("rb") as source:
            values = tomllib.load(source)
        for name in ("owner_key", "api_key", "storage_key"):
            override = os.environ.get("DOTS_BRIDGE_" + name.upper())
            if override or (name == "api_key" and override == ""):
                values[name] = override
        settings = cls.model_validate(values)
        if not settings.db_path.is_absolute():
            settings.db_path = path.parent / settings.db_path
        return settings


def write_config(path: str | Path, public_base_url: str) -> Path:
    """Create a new config with independent keys, refusing to overwrite any file."""
    path = Path(path).expanduser().resolve()
    settings = Settings(
        public_base_url=public_base_url,
        owner_key=secrets.token_urlsafe(32),
        storage_key=Fernet.generate_key().decode(),
    )
    values = settings.model_dump(mode="json")
    values.pop("webhook_proxy_url")
    values.pop("r2")
    values.pop("host_mcp_token_sha256")
    values["redirect_uri"] = ""
    content = (
        "# Keep this file private. Restart the server after changing settings.\n"
        "# An empty api_key requires a private application network.\n"
        "# Set redirect_uri to the exact callback shown by your plugin registration.\n\n"
        + "\n".join(
            f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in values.items()
        )
        + "\n"
    )
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as output:
        output.write(content)
    return path
