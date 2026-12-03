import argparse
import json
from pathlib import Path

from PIL import Image

from analysis import ALGORITHM_VERSION, MAX_PHOTOS, ingest, rank
from database import DEFAULT_PARAMS


def main():
    parser = argparse.ArgumentParser(description="Score local photos with the default Photo Bomb profile")
    parser.add_argument("photos", nargs="+", type=Path)
    args = parser.parse_args()
    if len(args.photos) > MAX_PHOTOS:
        parser.error(f"Choose at most {MAX_PHOTOS} photos")

    rows = []
    files = {}
    for photo_id, path in enumerate(sorted(args.photos), start=1):
        try:
            photo = ingest(path.read_bytes())
        except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError) as error:
            parser.error(f"Could not read {path}: {error}")
        rows.append({
            "id": photo_id, "filename": path.name, "sha256": photo["sha256"],
            "taken_at": photo["taken_at"], "bytes": photo["bytes"],
            "is_favorite": False, "is_protected": False, **photo["features"],
        })
        files[photo_id] = str(path)
    print(json.dumps({
        "algorithm_version": ALGORITHM_VERSION, "params": DEFAULT_PARAMS,
        "files": files, "result": rank(rows, DEFAULT_PARAMS),
    }, indent=2))


if __name__ == "__main__":
    main()
