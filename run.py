"""Command line entry point.

    python run.py demo          fill an empty club with invented members and two events
    python run.py dashboard
    python run.py check         in a second window while the dashboard runs
"""
import argparse
import sys


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Tournament and league organiser")
    parser.add_argument("step", choices=["demo", "dashboard", "check"])
    parser.add_argument("--port", type=int, default=8070)
    parser.add_argument("--fresh", action="store_true", help="with demo: replace everything with a new demo club")
    args = parser.parse_args()
    from organizer import db
    db.load_env()
    if args.step == "demo":
        from organizer import demo
        made = demo.create(force=args.fresh)
        print("  demo club created" if made else "  the club already has players, nothing changed (add --fresh to start again)")
    elif args.step == "dashboard":
        from organizer.server import serve
        serve(args.port)
    else:
        from organizer.check import check
        raise SystemExit(0 if check(args.port) else 1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit("\n  Stopped.")
