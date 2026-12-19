"""python -m stationwalk build | links | check | export | walk"""
import json
import sys
from pathlib import Path


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("build", "links", "check", "export", "walk"):
        print(__doc__.strip())
        return 2
    command, rest = sys.argv[1], sys.argv[2:]
    if command == "build":
        from .build import main as run
        return run(rest)
    if command == "links":
        from .links import main as run
        return run(rest)
    if command == "check":
        from .check import main as run
        return run(rest)
    if command == "export":
        from .export import main as run
        return run(rest)
    # walk DATABASE CRS FROM TO
    from .db import Walks
    if len(rest) != 4:
        print("usage: python -m stationwalk walk stationwalk.sqlite OXF 4 3")
        return 2
    print(json.dumps(Walks(Path(rest[0])).walk(rest[1], rest[2], rest[3]), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
