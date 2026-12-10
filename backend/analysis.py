from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from math import exp, log

import cv2
import numpy as np
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from prompting import DEFAULT_SHORTLIST_COUNT, PhotoPrompt


ALGORITHM_VERSION = "1.1.0"
PHOTO_FEATURE_VERSION = "1.0.0"
MAX_CLUSTER_SIZE = 12
MAX_IMAGE_PIXELS = 50_000_000
MAX_PHOTOS = 100

register_heif_opener()
cv2.setNumThreads(1)
cv2.ocl.setUseOpenCL(False)


def clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def capture_time(image):
    exif = image.getexif()
    details = exif.get_ifd(34665)
    timestamp = details.get(36867) or exif.get(36867)
    if not timestamp:
        return None
    try:
        captured = datetime.strptime(timestamp, "%Y:%m:%d %H:%M:%S")
        offset = details.get(36881) or exif.get(36881)
        if offset:
            captured = captured.replace(tzinfo=datetime.strptime(offset, "%z").tzinfo)
        else:
            captured = captured.replace(tzinfo=timezone.utc)
        return int(captured.timestamp())
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def jpeg_bytes(image):
    output = BytesIO()
    image.save(output, format="JPEG", quality=88)
    return output.getvalue()


def ingest(contents):
    with Image.open(BytesIO(contents)) as source:
        if source.width * source.height > MAX_IMAGE_PIXELS:
            raise Image.DecompressionBombError("Photos must be at most 50 megapixels")
        taken_at = capture_time(source)
        oriented = ImageOps.exif_transpose(source)
        width, height = oriented.size
        if "A" in oriented.getbands() or "transparency" in oriented.info:
            rgba = oriented.convert("RGBA")
            working = Image.new("RGB", rgba.size, "white")
            working.paste(rgba, mask=rgba.getchannel("A"))
        else:
            working = oriented.convert("RGB")
        working.thumbnail((1024, 1024), Image.Resampling.LANCZOS)

    gray = cv2.cvtColor(np.asarray(working), cv2.COLOR_RGB2GRAY)
    laplacian = cv2.Laplacian(gray, cv2.CV_64F)
    variances = [
        tile.var()
        for row in np.array_split(laplacian, 4, axis=0)
        for tile in np.array_split(row, 4, axis=1)
        if tile.size
    ]
    lap_var_p90 = float(np.percentile(variances, 90))
    sharpness = clamp(log(max(lap_var_p90, 20) / 20) / log(400 / 20))
    pixels = gray.astype(np.float64) / 255
    small = np.asarray(Image.fromarray(gray).resize((9, 8), Image.Resampling.LANCZOS))
    hash_bits = np.packbits((small[:, :-1] > small[:, 1:]).ravel())

    thumb = working.copy()
    thumb.thumbnail((320, 320), Image.Resampling.LANCZOS)
    return {
        "sha256": sha256(contents).hexdigest(),
        "bytes": len(contents),
        "width": width,
        "height": height,
        "taken_at": taken_at,
        "working": jpeg_bytes(working),
        "thumbnail": jpeg_bytes(thumb),
        "features": {
            "lap_var_p90": lap_var_p90,
            "s_sharp": sharpness,
            "mean_luma": float(pixels.mean()),
            "clip_lo": float((pixels < 0.02).mean()),
            "clip_hi": float((pixels > 0.98).mean()),
            "dhash": hash_bits.tobytes().hex(),
        },
    }


def stable_key(photo):
    return (
        photo["taken_at"] is None,
        photo["taken_at"] or 0,
        photo["sha256"],
        photo["filename"],
        photo["id"],
    )


def duplicate_groups(photos):
    photos = sorted(photos, key=stable_key)
    parents = list(range(len(photos)))
    sizes = [1] * len(photos)
    hashes = [int(photo["dhash"], 16) for photo in photos]

    def root(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def merge(left, right, *, exact=False):
        first, second = sorted((root(left), root(right)))
        if first != second and (exact or sizes[first] + sizes[second] <= MAX_CLUSTER_SIZE):
            parents[second] = first
            sizes[first] += sizes[second]

    first_by_hash = {}
    for index, photo in enumerate(photos):
        first = first_by_hash.setdefault(photo["sha256"], index)
        if first != index:
            merge(first, index, exact=True)

    for left, first in enumerate(photos):
        for right in range(left + 1, len(photos)):
            second = photos[right]
            if first["taken_at"] is None or second["taken_at"] is None:
                limit = 6
            elif second["taken_at"] - first["taken_at"] <= 120:
                limit = 10
            else:
                continue
            if (hashes[left] ^ hashes[right]).bit_count() <= limit:
                merge(left, right)

    groups = defaultdict(list)
    for index, photo in enumerate(photos):
        groups[root(index)].append(photo)
    return groups.values()


def exposure_score(mean_luma, clip_lo, clip_hi, target):
    brightness = clamp(1 - abs(mean_luma - target) / 0.35)
    return brightness * (1 - clamp((clip_lo + clip_hi) / 0.30))


def delete_probability(params, features):
    logit = params["b"] + sum(params[key] * value for key, value in features.items())
    return 1 / (1 + exp(-logit))


def explain(item, keeper, params, features):
    scores = item["metrics"]
    contributions = []
    if features["w_sharp"] > 0 and params["w_sharp"] > 0:
        contributions.append((params["w_sharp"] * features["w_sharp"], {
            "code": "blur", "label": "Blurry" if scores["sharpness"] < 0.45 else "Sharpness",
            "scoreKeys": ["sharpness"],
            "explanation": f"Sharpness scored {scores['sharpness']:.2f} out of 1.",
        }))
    if features["w_exp"] > 0 and params["w_exp"] > 0:
        label = "Uneven exposure"
        if scores["mean_luma"] < params["mu_target"] - 0.08:
            label = "Too dark"
        elif scores["mean_luma"] > params["mu_target"] + 0.08:
            label = "Too bright"
        contributions.append((params["w_exp"] * features["w_exp"], {
            "code": "exposure", "label": label, "scoreKeys": ["exposure"],
            "explanation": f"Mean brightness was {scores['mean_luma']:.2f} against your "
                           f"target of {params['mu_target']:.2f}. Exposure scored "
                           f"{scores['exposure']:.2f} out of 1.",
        }))
    if features["w_dup"]:
        exact = item["sha256"] == keeper["sha256"]
        contributions.append((params["w_dup"], {
            "code": "duplicate", "label": "Exact duplicate" if exact else "Near-duplicate",
            "scoreKeys": [],
            "explanation": f"This matches {keeper['filename']}. Its quality score is "
                           f"{keeper['q_score']:.2f} compared with {item['q_score']:.2f} here.",
        }))
    return [reason for _, reason in sorted(contributions, key=lambda item: -item[0])]


def rank(photos, params, *, prompt=None, relevance=None, shortlist_count=DEFAULT_SHORTLIST_COUNT):
    prompt = prompt or PhotoPrompt()
    relevance = relevance or {}
    entries = []
    eligible = []
    quality_weights = params["w_sharp"] + params["w_exp"]

    def quality_key(item):
        return (-item["q_score"], -item["metrics"]["sharpness"], *stable_key(item))

    for group in duplicate_groups(photos):
        scored = []
        for photo in group:
            sharpness = photo["s_sharp"]
            exposure = exposure_score(photo["mean_luma"], photo["clip_lo"], photo["clip_hi"],
                                      params["mu_target"])
            quality = (params["w_sharp"] * sharpness + params["w_exp"] * exposure)
            scored.append({
                **photo,
                "q_score": round(quality / quality_weights, 4) if quality_weights else 1.0,
                "metrics": {
                    "sharpness": round(sharpness, 4), "exposure": round(exposure, 4),
                    "mean_luma": round(photo["mean_luma"], 4),
                    "clip_lo": round(photo["clip_lo"], 4), "clip_hi": round(photo["clip_hi"], 4),
                    "lap_var_p90": round(photo["lap_var_p90"], 4),
                },
                "model_features": {"w_sharp": 1 - sharpness, "w_exp": 1 - exposure},
            })
        scored.sort(key=quality_key)
        winner = scored[0]
        keep_count = params["keep_per_cluster"]
        exact_keepers = {}
        for item in scored:
            exact_keepers.setdefault(item["sha256"], item)
        retained = {item["id"] for item in list(exact_keepers.values())[:keep_count or 1]}
        duplicate_group = len(scored) > 1

        for item in scored:
            photo_id = item["id"]
            match = exact_keepers[item["sha256"]]
            keeper = match if match["id"] != photo_id else winner
            features = item["model_features"]
            features["w_dup"] = int(duplicate_group and keep_count is not None and photo_id not in retained)
            score = round(delete_probability(params, features), 4)
            protected = item["is_favorite"] or item["is_protected"] or (
                duplicate_group and photo_id in retained
            )
            entry = {
                "photo_id": photo_id, "cluster_id": winner["id"],
                "cluster_size": len(scored), "is_best": duplicate_group and photo_id == winner["id"],
                "keeper_photo_id": keeper["id"] if keeper["id"] != photo_id else None,
                "q_score": item["q_score"], "d_score": score, "metrics": item["metrics"],
                "confidence": "high" if score >= 0.75 else "medium" if score >= 0.60 else "low",
                "model_features": features, "bytes": item["bytes"],
                "reason_details": explain(item, keeper, params, features),
                "borderline": False,
            }
            entries.append((item, entry))
            if not protected:
                eligible.append((item, entry))

    eligible.sort(key=lambda pair: (-pair[1]["d_score"], -pair[0]["bytes"], *stable_key(pair[0])))
    deck = [entry for _, entry in eligible if entry["model_features"]["w_dup"] or entry["d_score"] >= params["tau"]]
    borderline = [entry for _, entry in eligible
                  if not entry["model_features"]["w_dup"]
                  and round(params["tau"] - 0.10, 4) <= entry["d_score"] < params["tau"]]
    for entry in borderline[9::10]:
        entry["borderline"] = True
        entry["confidence"] = "low"
        deck.append(entry)

    ordered = sorted(entries, key=lambda pair: quality_key(pair[0]))
    ranked = [entry for _, entry in ordered]
    matches = []
    matched_hashes = set()
    for item, entry in ordered:
        if item["sha256"] not in matched_hashes and prompt.matches(item["filename"]):
            matches.append(entry)
            matched_hashes.add(item["sha256"])
    if relevance or prompt.criteria:
        def shortlist_score(entry):
            quality = entry["q_score"]
            semantic = relevance.get(entry["photo_id"], 0)
            if prompt.criteria:
                visual = prompt.score(entry["metrics"]) / len(prompt.criteria)
                return round(0.75 * visual + 0.15 * semantic + 0.10 * quality, 6)
            return round(0.70 * semantic + 0.30 * quality, 6)

        matches.sort(key=shortlist_score, reverse=True)
    shortlist = []
    seen = set()
    for entry in matches:
        cluster = entry["cluster_id"]
        if cluster not in seen:
            shortlist.append(entry["photo_id"])
            seen.add(cluster)
        if len(shortlist) == shortlist_count:
            break
    return {
        "photos": ranked,
        "delete_candidates": [entry["photo_id"] for entry in deck],
        "shortlist": shortlist,
    }
