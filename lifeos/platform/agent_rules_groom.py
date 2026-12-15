"""Daily V7-tick adapter for the canon-owned agent rules generator.

This stub deliberately owns no generated text. Once S-05's generator is on the
runtime branch, this job invokes it from the first existing V7 tick of each CT
day; repeated generation is the generator's deterministic no-diff path.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import importlib
import sys
from typing import Callable

from lifeos.platform.clock import CT  # the one Central-time setting, never a copy of the zone

DAILY_HOUR = 0
GENERATOR_MODULE = "lifeos.platform.rule_materializer"


def due(now: datetime) -> bool:
    """Run on the first hourly V7 tick in Central midnight's hour."""
    return now.astimezone(CT).hour == DAILY_HOUR


def _generator_main() -> Callable[[], int]:
    module = importlib.import_module(GENERATOR_MODULE)
    main = getattr(module, "main", None)
    if not callable(main):
        raise RuntimeError("generator_unavailable")
    return main


def run(now: datetime | None = None, generator: Callable[[], int] | None = None) -> int:
    """Invoke the S-05 generator only in the daily slot; safe no-op until it merges."""
    now = now or datetime.now(CT)
    if not due(now):
        print("agent-rules-groom: not_due", flush=True)
        return 0
    if generator is None:
        try:
            generator = _generator_main()
        except (ImportError, RuntimeError):
            print("agent-rules-groom: generator_not_merged", flush=True)
            return 0
    result = generator()
    if type(result) is not int:
        print("agent-rules-groom: invalid_generator_result", flush=True)
        return 1
    print(f"agent-rules-groom: {'ok' if result == 0 else 'failed'}", flush=True)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent-rules-groom")
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--live", action="store_true")
    try:
        parser.parse_args(argv)
    except SystemExit as error:
        return int(error.code)
    return run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
