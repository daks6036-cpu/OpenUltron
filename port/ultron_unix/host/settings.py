"""Server settings: defaults, environment, config file, and the hardened rules.

A public Ultron needs three things the desktop build never had: an explicit bind
policy, a real secret, and TLS (its own or a proxy's). Every rule here is
checked *before* a socket is opened, and a refusal always says what to change.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

from ultron_unix import paths
from ultron_unix.errors import PlatformError
from ultron_unix.host.constants import (  # noqa: E402 - re-exported below
    DEFAULT_HOST,
    DEFAULT_PORT,
    ENV_PREFIX,
    ERROR,
    LOG_LEVELS,
    RESERVED_PATHS,
    WARNING,
)
from ultron_unix.host.secrets import KeyMaterial, load_key_material, write_key_material
from ultron_unix.host.static import resolve_frontend


class ConfigError(PlatformError):
    """The settings cannot run safely; the message lists every problem."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("; ".join(problems))


def is_loopback(host: str) -> bool:
    """True for 127.0.0.0/8, ::1 and localhost."""
    import ipaddress

    cleaned = (host or "").strip().lower()
    if cleaned in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def is_wildcard(host: str) -> bool:
    return (host or "").strip() in ("0.0.0.0", "::", "*")


@dataclass(frozen=True)
class ServerSettings:
    """Everything the hosted server needs, already resolved and self-describing."""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    engine: str = ""
    model: str = ""
    workers: int = 1
    api_key: str = ""
    api_key_file: Path | None = None
    tls_cert: Path | None = None
    tls_key: Path | None = None
    trust_proxy: bool = False
    trusted_proxies: tuple[str, ...] = ("127.0.0.1", "::1")
    allowed_origins: tuple[str, ...] = ()
    rate_limit_rps: float = 20.0
    rate_burst: int = 40
    max_body_mb: int = 25
    frontend_dir: Path | None = None
    log_level: str = "info"
    access_log: bool = True
    enable_docs: bool = False
    pid_file: Path | None = None
    shutdown_timeout: int = 20
    keep_alive: int = 15
    limit_concurrency: int = 256
    allow_insecure: bool = False
    state_dir: Path = field(default_factory=paths.state_dir)
    config_file: Path | None = None

    # -- derived facts -------------------------------------------------
    @property
    def exposed(self) -> bool:
        """True when this process listens beyond its own machine."""
        return not is_loopback(self.host)

    @property
    def tls_enabled(self) -> bool:
        return bool(self.tls_cert and self.tls_key)

    @property
    def scheme(self) -> str:
        return "https" if self.tls_enabled or self.trust_proxy else "http"

    @property
    def base_url(self) -> str:
        host = "127.0.0.1" if is_wildcard(self.host) else self.host
        return f"{self.scheme}://{host}:{self.port}"

    def redacted(self) -> dict[str, object]:
        """Safe to log or print: no secret, only a fingerprint."""
        material = KeyMaterial(self.api_key, self.api_key_file)
        return {
            "host": self.host,
            "port": self.port,
            "engine": self.engine or "(configured)",
            "model": self.model or "(configured)",
            "workers": self.workers,
            "exposed": self.exposed,
            "tls": "self" if self.tls_enabled else ("proxy" if self.trust_proxy else "none"),
            "api_key": material.fingerprint(),
            "allowed_origins": list(self.allowed_origins),
            "rate_limit_rps": self.rate_limit_rps,
            "rate_burst": self.rate_burst,
            "max_body_mb": self.max_body_mb,
            "frontend_dir": str(self.frontend_dir) if self.frontend_dir else None,
            "log_level": self.log_level,
            "docs": self.enable_docs,
            "state_dir": str(self.state_dir),
        }

    # -- validation ----------------------------------------------------
    def problems(self) -> list[tuple[str, str]]:
        """(severity, message) for everything that needs attention."""
        found: list[tuple[str, str]] = []
        if not 1 <= int(self.port) <= 65535:
            found.append((ERROR, f"port {self.port} is outside 1-65535"))
        if not 1 <= int(self.workers) <= 16:
            found.append((ERROR, f"workers {self.workers} is outside 1-16"))
        if self.log_level.lower() not in LOG_LEVELS:
            found.append((ERROR, f"log level {self.log_level!r} is not one of {LOG_LEVELS}"))
        if self.rate_limit_rps <= 0:
            found.append((ERROR, "rate_limit_rps must be greater than 0"))
        if self.rate_burst < 1:
            found.append((ERROR, "rate_burst must be at least 1"))
        if self.max_body_mb < 1:
            found.append((ERROR, "max_body_mb must be at least 1"))
        if bool(self.tls_cert) != bool(self.tls_key):
            found.append((ERROR, "tls_cert and tls_key must be set together"))
        for label, path in (("tls_cert", self.tls_cert), ("tls_key", self.tls_key)):
            if path and not Path(path).is_file():
                found.append((ERROR, f"{label} {path} does not exist"))
        if self.api_key_file and not self.api_key:
            found.append((ERROR, f"api key file {self.api_key_file} is empty"))

        if self.exposed and not self.api_key and not self.allow_insecure:
            found.append(
                (
                    ERROR,
                    f"refusing to bind {self.host} without an API key: any client could use "
                    "Ultron's tools. Generate one with `ultron-unix server key --write` "
                    "or set ULTRON_SERVER_API_KEY",
                )
            )
        if (
            self.exposed
            and not self.tls_enabled
            and not self.trust_proxy
            and not self.allow_insecure
        ):
            found.append(
                (
                    ERROR,
                    "refusing to serve plaintext beyond localhost: the API key and every "
                    "prompt would cross the network in clear. Terminate TLS here "
                    "(--tls-cert/--tls-key) or behind a proxy (--trust-proxy)",
                )
            )
        if self.api_key and len(self.api_key) < 24:
            found.append(
                (WARNING, f"API key is only {len(self.api_key)} characters; 24+ is recommended")
            )
        if not self.api_key and not self.exposed:
            found.append(
                (WARNING, "no API key: anyone with access to this machine can drive Ultron")
            )
        if "*" in self.allowed_origins:
            found.append(
                (
                    ERROR,
                    "wildcard CORS with credentials lets any website act as the user; "
                    "list explicit origins instead",
                )
            )
        if self.frontend_dir is not None and not (
            Path(self.frontend_dir) / "index.html"
        ).is_file():
            found.append(
                (WARNING, f"{self.frontend_dir} has no index.html: the web UI will not load")
            )
        if self.frontend_dir is None:
            found.append((WARNING, "no built web UI found: API only"))
        if self.trust_proxy and not self.trusted_proxies:
            found.append((WARNING, "trust_proxy is on but trusted_proxies is empty"))
        if self.enable_docs and self.exposed:
            found.append(
                (
                    WARNING,
                    "/docs and /openapi.json are enabled on an exposed server: "
                    "they map every route for an attacker",
                )
            )
        return found

    def errors(self) -> list[str]:
        return [message for severity, message in self.problems() if severity == ERROR]

    def warnings(self) -> list[str]:
        return [message for severity, message in self.problems() if severity == WARNING]

    def require_valid(self) -> None:
        """Raise ConfigError listing every problem when any is fatal."""
        problems = self.errors()
        if problems:
            raise ConfigError(problems)

    def with_overrides(self, **kwargs: object) -> ServerSettings:
        """Copy with only the values that were actually provided."""
        clean = {key: value for key, value in kwargs.items() if value is not None}
        return replace(self, **clean)


def config_path() -> Path:
    """Where `server init` writes its TOML file."""
    return paths.config_dir() / "server.toml"


def _env(name: str) -> str | None:
    value = os.environ.get(f"{ENV_PREFIX}{name}")
    return value if value is not None and value.strip() != "" else None


def _env_flag(name: str) -> bool | None:
    raw = _env(name)
    if raw is None:
        return None
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_list(name: str) -> tuple[str, ...] | None:
    raw = _env(name)
    if raw is None:
        return None
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _from_toml(path: Path) -> dict[str, object]:
    """Read [server] from a server.toml file (missing file = defaults)."""
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError([f"cannot read {path}: {exc}"]) from exc
    section = data.get("server", data)
    if not isinstance(section, dict):
        raise ConfigError([f"{path}: [server] must be a table"])
    return section


def _path(value: object) -> Path | None:
    if value in (None, ""):
        return None
    return Path(str(value)).expanduser()


def load_settings(
    *,
    config_file: Path | None = None,
    overrides: dict[str, object] | None = None,
) -> ServerSettings:
    """Precedence: overrides > environment > TOML file > defaults."""
    file_path = Path(config_file).expanduser() if config_file else config_path()
    file_values = _from_toml(file_path)

    def pick(name: str, env_name: str, default: object) -> object:
        env_value = _env(env_name)
        if env_value is not None:
            return env_value
        if name in file_values:
            return file_values[name]
        return default

    key_path = _path(_env("API_KEY_FILE")) or _path(file_values.get("api_key_file")) or (
        paths.config_dir() / "api-key"
    )
    material = load_key_material(
        explicit_key=_env("API_KEY") or file_values.get("api_key"),
        key_file=key_path,
    )

    settings = ServerSettings(
        host=str(pick("host", "HOST", DEFAULT_HOST)),
        port=int(str(pick("port", "PORT", DEFAULT_PORT))),
        engine=str(pick("engine", "ENGINE", "")),
        model=str(pick("model", "MODEL", "")),
        workers=int(str(pick("workers", "WORKERS", 1))),
        api_key=material.key,
        api_key_file=material.path,
        tls_cert=_path(_env("TLS_CERT")) or _path(file_values.get("tls_cert")),
        tls_key=_path(_env("TLS_KEY")) or _path(file_values.get("tls_key")),
        trust_proxy=bool(
            _env_flag("TRUST_PROXY")
            if _env_flag("TRUST_PROXY") is not None
            else file_values.get("trust_proxy", False)
        ),
        trusted_proxies=_env_list("TRUSTED_PROXIES")
        or tuple(file_values.get("trusted_proxies", ("127.0.0.1", "::1"))),
        allowed_origins=_env_list("ALLOWED_ORIGINS")
        or tuple(file_values.get("allowed_origins", ())),
        rate_limit_rps=float(str(pick("rate_limit_rps", "RATE_LIMIT_RPS", 20.0))),
        rate_burst=int(str(pick("rate_burst", "RATE_BURST", 40))),
        max_body_mb=int(str(pick("max_body_mb", "MAX_BODY_MB", 25))),
        frontend_dir=resolve_frontend(
            _path(_env("FRONTEND_DIR")) or _path(file_values.get("frontend_dir"))
        ),
        log_level=str(pick("log_level", "LOG_LEVEL", "info")),
        access_log=bool(
            _env_flag("ACCESS_LOG")
            if _env_flag("ACCESS_LOG") is not None
            else file_values.get("access_log", True)
        ),
        enable_docs=bool(
            _env_flag("ENABLE_DOCS")
            if _env_flag("ENABLE_DOCS") is not None
            else file_values.get("enable_docs", False)
        ),
        pid_file=_path(_env("PID_FILE")) or _path(file_values.get("pid_file")),
        shutdown_timeout=int(str(pick("shutdown_timeout", "SHUTDOWN_TIMEOUT", 20))),
        keep_alive=int(str(pick("keep_alive", "KEEP_ALIVE", 15))),
        limit_concurrency=int(str(pick("limit_concurrency", "LIMIT_CONCURRENCY", 256))),
        allow_insecure=bool(
            _env_flag("ALLOW_INSECURE")
            if _env_flag("ALLOW_INSECURE") is not None
            else file_values.get("allow_insecure", False)
        ),
        state_dir=_path(pick("state_dir", "STATE_DIR", paths.state_dir())) or paths.state_dir(),
        config_file=file_path if file_path.exists() else None,
    )
    if overrides:
        settings = settings.with_overrides(**overrides)
    return settings


def write_config(settings: ServerSettings, path: Path | None = None) -> Path:
    """Write the non-secret settings as TOML (the key stays in its own file)."""
    target = path or config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Ultron server settings. The API key is deliberately NOT here:",
        f"# it lives in {settings.api_key_file} with mode 0600.",
        "[server]",
        f'host = "{settings.host}"',
        f"port = {settings.port}",
        f"workers = {settings.workers}",
        f"rate_limit_rps = {settings.rate_limit_rps:g}",
        f"rate_burst = {settings.rate_burst}",
        f"max_body_mb = {settings.max_body_mb}",
        f'log_level = "{settings.log_level}"',
        f"access_log = {str(settings.access_log).lower()}",
        f"enable_docs = {str(settings.enable_docs).lower()}",
        f"trust_proxy = {str(settings.trust_proxy).lower()}",
        f"allow_insecure = {str(settings.allow_insecure).lower()}",
        f'state_dir = "{settings.state_dir}"',
    ]
    if settings.engine:
        lines.append(f'engine = "{settings.engine}"')
    if settings.model:
        lines.append(f'model = "{settings.model}"')
    if settings.frontend_dir:
        lines.append(f'frontend_dir = "{settings.frontend_dir}"')
    if settings.allowed_origins:
        origins = ", ".join(f'"{origin}"' for origin in settings.allowed_origins)
        lines.append(f"allowed_origins = [{origins}]")
    if settings.tls_cert and settings.tls_key:
        lines += [f'tls_cert = "{settings.tls_cert}"', f'tls_key = "{settings.tls_key}"']
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def initialise(
    *, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, force: bool = False
) -> tuple[Path, KeyMaterial]:
    """Create the config file and a fresh API key, both with safe permissions."""
    settings = load_settings()
    settings = settings.with_overrides(host=host, port=port)
    key_path = Path(settings.api_key_file or (paths.config_dir() / "api-key")).expanduser()
    material = write_key_material(key_path, force=force)
    settings = settings.with_overrides(api_key=material.key, api_key_file=key_path)
    return write_config(settings), material


__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "ENV_PREFIX",
    "ERROR",
    "LOG_LEVELS",
    "RESERVED_PATHS",
    "WARNING",
    "ConfigError",
    "ServerSettings",
    "config_path",
    "initialise",
    "is_loopback",
    "is_wildcard",
    "load_settings",
    "write_config",
]
