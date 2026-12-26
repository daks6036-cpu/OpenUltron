"""``ultron-unix server ...``: init, check, run, key, env.

Keep the CLI boring: every command either prints what it did or exits non-zero
with the command that fixes it.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ultron_unix.host import probe
from ultron_unix.host import settings as settings_mod
from ultron_unix.host.settings import ConfigError, ServerSettings, load_settings


def _load(args: argparse.Namespace) -> ServerSettings:
    overrides: dict[str, object] = {}
    for field, attribute in (
        ("host", "host"),
        ("port", "port"),
        ("engine", "engine"),
        ("model", "model"),
        ("workers", "workers"),
        ("tls_cert", "tls_cert"),
        ("tls_key", "tls_key"),
        ("log_level", "log_level"),
        ("pid_file", "pid_file"),
        ("frontend_dir", "frontend_dir"),
        ("rate_limit_rps", "rate_limit"),
        ("rate_burst", "rate_burst"),
        ("max_body_mb", "max_body_mb"),
    ):
        value = getattr(args, attribute, None)
        if value is not None:
            overrides[field] = value
    if getattr(args, "trust_proxy", False):
        overrides["trust_proxy"] = True
    if getattr(args, "allow_insecure", False):
        overrides["allow_insecure"] = True
    if getattr(args, "enable_docs", False):
        overrides["enable_docs"] = True
    if getattr(args, "trusted_proxies", None):
        overrides["trusted_proxies"] = tuple(
            item.strip() for item in args.trusted_proxies.split(",") if item.strip()
        )
    if getattr(args, "allowed_origins", None):
        overrides["allowed_origins"] = tuple(
            item.strip() for item in args.allowed_origins.split(",") if item.strip()
        )
    return load_settings(config_file=args.config, overrides=overrides)


def _report(checks: list[probe.Check]) -> int:
    print(probe.render(checks))
    return 1 if probe.failures(checks) else 0


def cmd_check(args: argparse.Namespace) -> int:
    settings = _load(args)
    checks = probe.run_checks(settings)
    if args.json:
        payload = {"settings": settings.redacted(), "checks": probe.as_dict(checks)}
        print(json.dumps(payload, indent=2))
        return 1 if probe.failures(checks) else 0
    return _report(checks)


def cmd_run(args: argparse.Namespace) -> int:
    from ultron_unix.host.runner import serve

    settings = _load(args)
    checks = probe.run_checks(settings)
    if probe.failures(checks):
        _report(checks)
        print("\nrefusing to start until the errors above are fixed", file=sys.stderr)
        return 1
    if probe.warnings(checks):
        print(probe.render(probe.warnings(checks)), file=sys.stderr)
    try:
        return serve(settings)
    except ConfigError as exc:
        for problem in exc.problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1


def cmd_init(args: argparse.Namespace) -> int:
    target_settings = load_settings(config_file=args.config)
    target_settings = target_settings.with_overrides(host=args.host, port=args.port)
    key_path = Path(target_settings.api_key_file or "").expanduser()
    if not str(key_path):
        key_path = settings_mod.config_path().parent / "api-key"
    from ultron_unix.host.secrets import write_key_material

    existing = key_path.exists()
    material = write_key_material(key_path, force=args.force)
    target_settings = target_settings.with_overrides(api_key=material.key, api_key_file=key_path)
    config_file = settings_mod.write_config(target_settings, path=args.config)

    print(f"config   : {config_file}")
    print(f"api key  : {key_path}  (mode 0600, {material.fingerprint()})")
    if existing and args.force:
        print("             previous key replaced; update any client that used it")
    print()
    print("next:")
    print("  1. build the web UI once:  cd frontend && npm ci && npm run build")
    print("  2. check the machine:      ultron-unix server check")
    print("  3. start it:               ultron-unix server run --trust-proxy")
    print("  4. install the service:    sudo port/deploy/server/install-server.sh")
    return 0


def cmd_key(args: argparse.Namespace) -> int:
    from ultron_unix.host.secrets import fingerprint, generate_api_key, write_key_file

    settings = load_settings(config_file=args.config)
    key = generate_api_key()
    if args.write:
        target = Path(settings.api_key_file or (Path.cwd() / "api-key")).expanduser()
        write_key_file(target, key, force=args.force)
        print(f"wrote {target} (mode 0600, {fingerprint(key)})")
    if args.print_key:
        print(key)
    elif not args.write:
        print(f"generated {fingerprint(key)} (use --write to store it, --print to show it)")
    return 0


def cmd_env(args: argparse.Namespace) -> int:
    settings = _load(args)
    print(json.dumps(settings.redacted(), indent=2, sort_keys=True))
    problems = settings.errors()
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    return 1 if problems else 0


def build_parser() -> argparse.ArgumentParser:
    """The `server` sub-command tree."""
    parser = argparse.ArgumentParser(
        prog="ultron-unix server",
        description="Run Ultron as a hardened, internet-exposed server.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def common(target: argparse.ArgumentParser) -> None:
        target.add_argument("--config", type=Path, help="server.toml path")
        target.add_argument("--host")
        target.add_argument("--port", type=int)
        target.add_argument("--engine")
        target.add_argument("--model")
        target.add_argument("--workers", type=int)
        target.add_argument("--tls-cert", type=Path, dest="tls_cert")
        target.add_argument("--tls-key", type=Path, dest="tls_key")
        target.add_argument("--trust-proxy", action="store_true", dest="trust_proxy")
        target.add_argument("--trusted-proxies", dest="trusted_proxies")
        target.add_argument("--allowed-origins", dest="allowed_origins")
        target.add_argument("--rate-limit", type=float, dest="rate_limit")
        target.add_argument("--rate-burst", type=int, dest="rate_burst")
        target.add_argument("--max-body-mb", type=int, dest="max_body_mb")
        target.add_argument("--frontend-dir", type=Path, dest="frontend_dir")
        target.add_argument("--log-level")
        target.add_argument("--pid-file", type=Path, dest="pid_file")
        target.add_argument("--enable-docs", action="store_true", dest="enable_docs")
        target.add_argument(
            "--allow-insecure",
            action="store_true",
            dest="allow_insecure",
            help="start even without a key/TLS (only for a private network)",
        )

    run = sub.add_parser("run", help="start the server in the foreground")
    common(run)
    run.set_defaults(handler=cmd_run)

    check = sub.add_parser("check", help="preflight: what would stop it from working")
    common(check)
    check.add_argument("--json", action="store_true")
    check.set_defaults(handler=cmd_check)

    init = sub.add_parser("init", help="write config.toml and a fresh API key")
    init.add_argument("--config", type=Path)
    init.add_argument("--host", default=settings_mod.DEFAULT_HOST)
    init.add_argument("--port", type=int, default=settings_mod.DEFAULT_PORT)
    init.add_argument("--force", action="store_true", help="replace an existing key")
    init.set_defaults(handler=cmd_init)

    key = sub.add_parser("key", help="generate an API key")
    key.add_argument("--config", type=Path)
    key.add_argument("--write", action="store_true", help="store it in the key file (0600)")
    key.add_argument("--force", action="store_true")
    key.add_argument(
        "--print",
        action="store_true",
        dest="print_key",
        help="print the key itself (it will be in your shell history)",
    )
    key.set_defaults(handler=cmd_key)

    env = sub.add_parser("env", help="show resolved settings with the key redacted")
    common(env)
    env.set_defaults(handler=cmd_env)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args) or 0)
    except ConfigError as exc:
        for problem in exc.problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
