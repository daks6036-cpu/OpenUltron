"""``ultron-unix``: run Ultron with the Linux/macOS platform layer swapped in.

ultron-unix serve          # same argv as `ultron serve`, ported layer active
ultron-unix doctor         # platform report
ultron-unix server run     # hardened server deployment (docs/server.md)
ultron-unix start          # what `Start Ultron.cmd` did: checks, then the app
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in {"tray", "desktop"}:
        from ultron_unix import tray

        return tray.main(args[1:])
    if args and args[0] == "start":
        from ultron_unix import launcher

        return launcher.main(args[1:])
    if args and args[0] == "server":
        from ultron_unix.host import cli as server_cli

        return server_cli.main(args[1:])
    if args and args[0] in {"doctor", "platform"}:
        from ultron_unix import doctor

        return doctor.main(args[1:])

    from ultron_unix.activation import activate

    swapped = activate()
    if not swapped:
        print(
            "ultron-unix: could not import the Ultron package (is `openjarvis` installed? "
            "pip install -e . from the repository root).",
            file=sys.stderr,
        )
        return 2
    print(f"ultron-unix: ported backends active for {', '.join(swapped)}", file=sys.stderr)
    from ultron.cli import main as cli_main

    cli_main(args)  # type: ignore[arg-type]
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
