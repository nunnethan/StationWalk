"""python -m stationwalk build | links | check | export | walk | doors | side"""
import json
import sys
from pathlib import Path


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("build", "links", "check", "export", "walk", "doors", "side"):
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
    if command == "doors":
        from .doors.build import main as run
        return run(rest)
    if command == "side":
        # side DATABASE CRS PLATFORM BEFORE
        from .doors.db import Sides
        if len(rest) != 4:
            print("usage: python -m stationwalk side stationwalk-doors.sqlite ACT 1 MAO")
            return 2
        print(json.dumps(Sides(Path(rest[0])).side(rest[1], rest[2], rest[3]), indent=2, ensure_ascii=False))
        return 0
    # walk DATABASE CRS FROM TO
    from .db import Walks
    if len(rest) != 4:
        print("usage: python -m stationwalk walk stationwalk.sqlite OXF 4 3")
        return 2
    print(json.dumps(Walks(Path(rest[0])).walk(rest[1], rest[2], rest[3]), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
