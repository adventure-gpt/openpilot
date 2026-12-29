"""One route from the Valhalla in a folder, for offline_router.py: the request on stdin, the answer on stdout, both JSON (WhiskersPilot).

Started with `python -I`, so only the standard library and the folder's own package are used. Not for importing.
"""
import json
import os
import sys
from pathlib import Path

CACHE = 96 * 1024 * 1024  # bytes of map kept in memory while looking for the way. The rest is read from the file, which is memory-mapped


def main(folder: Path) -> int:
  request = json.load(sys.stdin)
  if hasattr(os, "nice"):
    os.nice(5)  # driving goes first
  sys.path.insert(0, str(folder / "python"))
  try:
    from valhalla import Actor, ValhallaError, get_config
  except Exception as e:  # made for another processor or Python
    print(json.dumps({"error": f"Valhalla can't be loaded ({type(e).__name__})"}))
    return 2
  try:
    config = get_config(tile_extract=str(folder / "tiles.tar"), tile_dir="")
    config["mjolnir"]["max_cache_size"] = CACHE
    print(json.dumps(Actor(config).route(request)))
  except ValhallaError as e:
    print(json.dumps({"error": str(e)[:120]}))  # Valhalla's own words, such as "No path could be found for input"
    return 3
  except Exception as e:
    print(json.dumps({"error": type(e).__name__}))
    return 4
  return 0


if __name__ == "__main__":
  sys.exit(main(Path(sys.argv[1])))
