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


def _policy(args: argparse.Namespace):
    from ultron_unix.host.supervisor import RestartPolicy

    settings = _load(args)
    url = args.health_url
    if not url and args.restart != "never":
        # Watch the loopback address the server actually binds when it can: a
        # proxy in front does not need a key for /healthz, and this stays off
        # the public interface.
        host = settings.host if settings.host not in ("0.0.0.0", "::") else "127.0.0.1"
        url = f"http://{host}:{settings.port}/healthz"
    return RestartPolicy(
        mode=args.restart,
        delay_s=args.restart_delay,
        max_restarts=args.max_restarts,
        health_url="" if args.no_health else url,
        health_interval_s=args.health_interval,
        health_misses=args.health_misses,
    )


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
    if args.restart != "never":
        from ultron_unix.host.supervisor import supervise

        policy = _policy(args)
        if problems := policy.errors():
            for problem in problems:
                print(f"error: {problem}", file=sys.stderr)
            return 2
        print(
            f"supervising: restart {policy.mode}"
            + (f", checking {policy.health_url} every {policy.health_interval_s:.0f} s"
               if policy.watching else "")
            + (f", at most {policy.max_restarts} restart(s)" if policy.max_restarts else ""),
            file=sys.stderr,
        )
        # The child gets the same arguments minus the supervision flags, so it
        # runs the normal foreground server (and refuses to start on its own terms).
        return supervise(policy, _child_argv(sys.argv[1:]))
    try:
        return serve(settings)
    except ConfigError as exc:
        for problem in exc.problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1


SUPERVISION_FLAGS = (
    "--restart",
    "--restart-delay",
    "--max-restarts",
    "--health-url",
    "--health-interval",
    "--health-misses",
    "--no-health",
)


def _child_argv(argv: list[str]) -> list[str]:
    """Drop the supervision flags: the child runs the plain foreground server."""
    out: list[str] = []
    index = 0
    while index < len(argv):
        item = argv[index]
        name = item.split("=", 1)[0]
        if name in SUPERVISION_FLAGS:
            takes_value = "=" not in item and name != "--no-health"
            index += 2 if takes_value else 1
            continue
        out.append(item)
        index += 1
    return out or ["server", "run"]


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
    run.add_argument(
        "--restart",
        choices=("always", "on-failure", "never"),
        default="never",
        help="keep a supervisor parent that restarts the server (default never; a "
        "service manager already does this). 'always' also restarts it after a clean exit",
    )
    run.add_argument(
        "--restart-delay", type=float, default=3.0, help="first wait before a restart, seconds"
    )
    run.add_argument(
        "--max-restarts", type=int, default=0, help="give up after N restarts (0 = forever)"
    )
    run.add_argument(
        "--health-url",
        dest="health_url",
        default="",
        help="check this URL (default http://<host>:<port>/healthz) and restart when it stops "
        "answering; this is what catches a live process with a dead socket",
    )
    run.add_argument(
        "--health-interval", type=float, default=30.0, help="seconds between health checks"
    )
    run.add_argument(
        "--health-misses", type=int, default=3, help="failed checks in a row before a restart"
    )
    run.add_argument(
        "--no-health",
        action="store_true",
        dest="no_health",
        help="restart on exit only, do not poll /healthz",
    )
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
