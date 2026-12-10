import json
import os
from contextlib import asynccontextmanager
from functools import cache
from hashlib import sha256
from pathlib import Path
from statistics import median
from typing import Annotated, Literal
from uuid import uuid4

import numpy as np
from fastapi import APIRouter, FastAPI, File, HTTPException, Response, UploadFile
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from analysis import ALGORITHM_VERSION, MAX_PHOTOS, PHOTO_FEATURE_VERSION, ingest, rank
from database import (
    DEFAULT_PARAMS, PHOTO_FIELDS, apply_manual, connect, initialize, learn, profile,
    quiz_params, replay_profile, save_profile, timestamp,
)
from prompt_model import EMBEDDING_DTYPE, MODEL_VERSION, PromptModelUnavailable, load_prompt_model
from prompting import DEFAULT_SHORTLIST_COUNT, MAX_PROMPT_LENGTH, parse_prompt


MAX_UPLOAD_BYTES = 25 * 1024 * 1024
DEMO_PHOTO_DIR = Path(__file__).with_name("demo_photos")
DEMO_PHOTOS = (
    ("Golden hour.jpg", "golden-hour.jpg"),
    ("A little wander.jpg", "a-little-wander.jpg"),
    ("Sunday market.jpg", "sunday-market.jpg"),
    ("Quiet mornings.jpg", "quiet-mornings.jpg"),
    ("Coastline.jpg", "coastline.jpg"),
    ("Room to breathe.jpg", "room-to-breathe.jpg"),
    ("The long way home.jpg", "golden-hour.jpg"),
    ("City in bloom.jpg", "city-in-bloom.jpg"),
    ("Desert days.jpg", "desert-days.jpg"),
    ("Blue hour.jpg", "blue-hour.jpg"),
    ("Among the pines.jpg", "among-the-pines.jpg"),
    ("A slow afternoon.jpg", "a-slow-afternoon.jpg"),
    ("After the rain.jpg", "after-the-rain.jpg"),
    ("On the road.jpg", "on-the-road.jpg"),
    ("Open water.jpg", "open-water.jpg"),
    ("Little details.jpg", "little-details.jpg"),
    ("Weekend away.jpg", "weekend-away.jpg"),
    ("Morning light.jpg", "morning-light.jpg"),
    ("The garden.jpg", "the-garden.jpg"),
    ("Far from here.jpg", "far-from-here.jpg"),
    ("A warm afternoon.jpg", "a-warm-afternoon.jpg"),
    ("By the water.jpg", "by-the-water.jpg"),
    ("Little escape.jpg", "little-escape.jpg"),
    ("City lights.jpg", "city-lights.jpg"),
    ("Wild and free.jpg", "wild-and-free.jpg"),
    ("Somewhere sunny.jpg", "somewhere-sunny.jpg"),
    ("Across the hills.jpg", "across-the-hills.jpg"),
    ("Soft skies.jpg", "soft-skies.jpg"),
    ("Take the scenic route.jpg", "take-the-scenic-route.jpg"),
    ("Copy of Among the pines.jpg", "among-the-pines.jpg"),
)
DEMO_FILENAME_ALIASES = {"Among the pines (copy).jpg": "Copy of Among the pines.jpg"}
PositiveID = Annotated[int, Field(strict=True, gt=0)]
UnitValue = Annotated[float, Field(ge=0, le=1)]
Weight = Annotated[float, Field(ge=0, le=6)]
Duration = Annotated[int, Field(ge=0, le=86_400_000)]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Quiz(Payload):
    lighting: Literal["brighter", "neutral", "darker"] | None = None
    sharpness: Literal["crisp", "neutral", "soft"] | None = None
    cleanup: Literal["careful", "balanced", "aggressive"] | None = None
    duplicates: Literal["best_only", "top_two", "keep_all"] | None = None


class ManualPreferences(Payload):
    w_sharp: Weight = DEFAULT_PARAMS["w_sharp"]
    w_exp: Weight = DEFAULT_PARAMS["w_exp"]
    w_dup: Weight = DEFAULT_PARAMS["w_dup"]
    tau: UnitValue = DEFAULT_PARAMS["tau"]
    mu_target: UnitValue = DEFAULT_PARAMS["mu_target"]
    keep_per_cluster: Literal[1, 2] | None = DEFAULT_PARAMS["keep_per_cluster"]


class Favorite(Payload):
    is_favorite: bool


class PhotoSelection(Payload):
    photo_ids: Annotated[list[PositiveID], Field(min_length=1, max_length=MAX_PHOTOS)]


class Selection(PhotoSelection):
    prompt: Annotated[str, Field(max_length=MAX_PROMPT_LENGTH)] = ""
    shortlist_count: Annotated[int, Field(strict=True, ge=1, le=MAX_PHOTOS)] = DEFAULT_SHORTLIST_COUNT


class PreferenceNote(Payload):
    note: Annotated[str, Field(max_length=MAX_PROMPT_LENGTH)]


class Decision(Payload):
    photo_id: PositiveID
    action: Literal["keep", "delete"]
    reason: Literal["sentimental", "like_it"] | None = None
    opened_why: bool = False
    ms_to_decide: Duration


class Study(Payload):
    photo_ids: Annotated[list[PositiveID], Field(min_length=1, max_length=10)]
    manual_duration_ms: Duration | None = None
    shortlist_duration_ms: Duration | None = None
    ease_rating: Annotated[int, Field(ge=1, le=5)] | None = None


def user_exists(db, session_id):
    if db.execute("SELECT 1 FROM users WHERE id = ?", (session_id,)).fetchone() is None:
        raise HTTPException(404, "Session not found")


def preference_note(db, session_id):
    row = db.execute("SELECT note FROM preference_notes WHERE user_id = ?", (session_id,)).fetchone()
    return row["note"] if row else ""


def find_run(db, session_id, run_id):
    row = db.execute(
        "SELECT * FROM analysis_runs WHERE user_id = ? AND id = ?", (session_id, run_id),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Analysis run not found")
    return row


def photo_fields(row, session_id):
    data = dict(row)
    data.pop("purged_at")
    photo_url = f"/api/sessions/{session_id}/photos/{row['id']}"
    data["thumbnail_url"] = f"{photo_url}/thumbnail"
    data["image_url"] = f"{photo_url}/image"
    for flag in ("is_favorite", "is_protected"):
        data[flag] = bool(data[flag])
    return data


@cache
def demo_files():
    photos = {}
    for filename, asset in DEMO_PHOTOS:
        contents = (DEMO_PHOTO_DIR / asset).read_bytes()
        photos[filename, sha256(contents).hexdigest()] = contents
    return photos


def save_photos(db, session_id, decoded):
    rows = []
    for filename, photo in decoded:
        photo_id = db.execute(
            """INSERT INTO photos (user_id, filename, sha256, bytes, width, height,
               taken_at, thumbnail, working) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (session_id, filename, photo["sha256"], photo["bytes"], photo["width"],
             photo["height"], photo["taken_at"], photo["thumbnail"], photo["working"]),
        ).lastrowid
        db.execute(
            """INSERT INTO photo_features VALUES (:photo_id, :version, :lap_var_p90, :s_sharp,
               :mean_luma, :clip_lo, :clip_hi, :dhash)""",
            {"photo_id": photo_id, "version": PHOTO_FEATURE_VERSION, **photo["features"]},
        )
        rows.append(db.execute(
            f"SELECT {PHOTO_FIELDS} FROM photos p WHERE p.id = ?", (photo_id,),
        ).fetchone())
    return rows


def active_decisions(db, run_id):
    return db.execute(
        "SELECT * FROM decisions WHERE run_id = ? AND undone_at IS NULL ORDER BY position", (run_id,),
    ).fetchall()


def decision_payload(row):
    return {**dict(row), "opened_why": bool(row["opened_why"])}


def review_summary(result, decisions):
    deletes = [row["photo_id"] for row in decisions if row["action"] == "delete"]
    sizes = {photo["photo_id"]: photo["bytes"] for photo in result["photos"]}
    return {
        "delete_count": len(deletes), "keep_count": len(decisions) - len(deletes),
        "delete_photo_ids": deletes, "selected_file_bytes": sum(sizes[photo_id] for photo_id in deletes),
    }


def library_photo_ids(db, session_id, photo_ids):
    if not photo_ids:
        return set()
    slots = ",".join("?" for _ in photo_ids)
    rows = db.execute(
        f"""SELECT id FROM photos WHERE user_id = ? AND trashed_at IS NULL
            AND purged_at IS NULL AND id IN ({slots})""", (session_id, *photo_ids),
    )
    return {row["id"] for row in rows}


def run_payload(db, row):
    result = json.loads(row["result_json"])
    decisions = active_decisions(db, row["id"])
    deck_ids = set(result["delete_candidates"])
    if row["confirmed_at"] is None:
        deck_ids &= library_photo_ids(db, row["user_id"], deck_ids) | {decision["photo_id"] for decision in decisions}
    suggestions = [photo for photo in result["photos"] if photo["photo_id"] in deck_ids
                   and not photo["borderline"]]
    return {
        "id": row["id"], "created_at": row["created_at"], "confirmed_at": row["confirmed_at"],
        "algorithm_version": row["algo_version"], "profile_version": row["profile_version"],
        "params": json.loads(row["params_json"]), "result": result,
        "review_photo_ids": [photo_id for photo_id in result["delete_candidates"] if photo_id in deck_ids],
        "decisions": [decision_payload(decision) for decision in decisions],
        "suggestion_count": len(suggestions),
        "suggested_file_bytes": sum(photo["bytes"] for photo in suggestions),
        "summary": review_summary(result, decisions),
        "can_undo": row["confirmed_at"] is None and len(decisions) > row["undo_floor"],
    }


def create_app(database_path=None):
    path = Path(database_path or os.getenv("PHOTO_BOMB_DB") or Path(__file__).with_name("app.db"))

    @asynccontextmanager
    async def lifespan(_app):
        initialize(path)
        yield

    app = FastAPI(title="Photo Bomb API", lifespan=lifespan)
    sessions = APIRouter(prefix="/api/sessions")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @sessions.post("", status_code=201)
    def create_session():
        session_id = str(uuid4())
        with connect(path, write=True) as db:
            db.execute("INSERT INTO users VALUES (?, ?)", (session_id, timestamp()))
            current = save_profile(db, session_id, "default", DEFAULT_PARAMS)
        return {"id": session_id, "profile": current, "preference_note": ""}

    @sessions.get("/{session_id}")
    def get_session(session_id: str):
        with connect(path) as db:
            user_exists(db, session_id)
            current = profile(db, session_id)
            note = preference_note(db, session_id)
        return {"id": session_id, "profile": current, "preference_note": note}

    @sessions.put("/{session_id}/preference-note")
    def save_preference_note(session_id: str, preferences: PreferenceNote):
        note = preferences.note.strip()
        with connect(path, write=True) as db:
            user_exists(db, session_id)
            db.execute(
                """INSERT INTO preference_notes (user_id, note) VALUES (?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET note = excluded.note""", (session_id, note),
            )
        return {"preference_note": note}

    @sessions.delete("/{session_id}", status_code=204)
    def delete_session(session_id: str):
        with connect(path, write=True) as db:
            db.execute("DELETE FROM users WHERE id = ?", (session_id,))

    @sessions.post("/{session_id}/quiz")
    def save_quiz(session_id: str, quiz: Quiz):
        answers = quiz.model_dump(exclude_none=True)
        with connect(path, write=True) as db:
            user_exists(db, session_id)
            current = save_profile(db, session_id, "quiz", quiz_params(answers))
            db.executemany(
                "INSERT INTO quiz_responses VALUES (?, ?, ?, ?)",
                [(session_id, current["version"], question, answer) for question, answer in answers.items()],
            )
        return current

    @sessions.patch("/{session_id}/profile")
    def edit_preferences(session_id: str, settings: ManualPreferences):
        changes = settings.model_dump(exclude_unset=True)
        with connect(path, write=True) as db:
            user_exists(db, session_id)
            current = profile(db, session_id)
            if changes:
                updated = apply_manual(current["params"], changes)
                current = save_profile(db, session_id, "manual", updated, changes)
        return current

    @sessions.get("/{session_id}/photos")
    def list_photos(session_id: str, album: Literal["library", "recently-deleted"] = "library"):
        with connect(path) as db:
            user_exists(db, session_id)
            rows = db.execute(
                f"""SELECT {PHOTO_FIELDS} FROM photos p WHERE p.user_id = ?
                    AND p.purged_at IS NULL AND (p.trashed_at IS NOT NULL) = ? ORDER BY p.id""",
                (session_id, album == "recently-deleted"),
            ).fetchall()
        return {"photos": [photo_fields(row, session_id) for row in rows]}

    @sessions.post("/{session_id}/photos", status_code=201)
    def upload_photos(
        session_id: str,
        files: Annotated[list[UploadFile], File(min_length=1, max_length=MAX_PHOTOS)],
    ):
        with connect(path) as db:
            user_exists(db, session_id)
        decoded = []
        for file in files:
            name = (file.filename or "photo").replace("\\", "/").rsplit("/", 1)[-1] or "photo"
            contents = file.file.read(MAX_UPLOAD_BYTES + 1)
            if len(contents) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, f"{name} exceeds the 25 MiB limit")
            try:
                decoded.append((name, ingest(contents)))
            except Image.DecompressionBombError as error:
                raise HTTPException(413, f"{name} exceeds the 50 megapixel limit") from error
            except (OSError, ValueError, SyntaxError, EOFError) as error:
                raise HTTPException(422, f"{name} could not be opened as a supported photo") from error

        with connect(path, write=True) as db:
            user_exists(db, session_id)
            rows = save_photos(db, session_id, decoded)
        return {"photos": [photo_fields(row, session_id) for row in rows]}

    @sessions.post("/{session_id}/photos/demo")
    def seed_demo_photos(session_id: str):
        with connect(path, write=True) as db:
            user_exists(db, session_id)
            rows = db.execute(
                f"SELECT {PHOTO_FIELDS} FROM photos p WHERE p.user_id = ? ORDER BY p.id", (session_id,),
            ).fetchall()
            catalog = demo_files()
            existing = {(DEMO_FILENAME_ALIASES.get(row["filename"], row["filename"]), row["sha256"]) for row in rows}
            if not rows or existing.intersection(catalog):
                missing = ((key[0], ingest(contents)) for key, contents in catalog.items() if key not in existing)
                rows.extend(save_photos(db, session_id, missing))
        return {"photos": [photo_fields(row, session_id) for row in rows if row["purged_at"] is None]}

    @sessions.post("/{session_id}/photos/trash")
    def trash_photos(session_id: str, selection: PhotoSelection):
        photo_ids = sorted(set(selection.photo_ids))
        slots = ",".join("?" for _ in photo_ids)
        with connect(path, write=True) as db:
            user_exists(db, session_id)
            rows = db.execute(
                f"""UPDATE photos SET trashed_at = COALESCE(trashed_at, ?)
                    WHERE user_id = ? AND purged_at IS NULL AND id IN ({slots})
                    RETURNING id, trashed_at""", (timestamp(), session_id, *photo_ids),
            ).fetchall()
            if len(rows) != len(photo_ids):
                raise HTTPException(404, "One or more selected photos are unavailable")
        return {"photos": [dict(row) for row in rows]}

    @sessions.get("/{session_id}/photos/{photo_id}/{variant}", response_class=Response)
    def photo_image(session_id: str, photo_id: int, variant: Literal["thumbnail", "image"]):
        column = "thumbnail" if variant == "thumbnail" else "working"
        with connect(path) as db:
            row = db.execute(
                f"SELECT {column} FROM photos WHERE user_id = ? AND id = ? AND purged_at IS NULL", (session_id, photo_id),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "Photo not found")
        return Response(content=row[0], media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @sessions.patch("/{session_id}/photos/{photo_id}")
    def set_favorite(session_id: str, photo_id: int, favorite: Favorite):
        with connect(path, write=True) as db:
            result = db.execute(
                "UPDATE photos SET is_favorite = ? WHERE user_id = ? AND id = ? AND purged_at IS NULL",
                (favorite.is_favorite, session_id, photo_id),
            )
            if result.rowcount == 0:
                raise HTTPException(404, "Photo not found")
        return favorite

    @sessions.post("/{session_id}/photos/{photo_id}/restore", status_code=204)
    def restore_photo(session_id: str, photo_id: int):
        with connect(path, write=True) as db:
            result = db.execute(
                "UPDATE photos SET trashed_at = NULL WHERE user_id = ? AND id = ? AND purged_at IS NULL", (session_id, photo_id),
            )
            if result.rowcount == 0:
                raise HTTPException(404, "Photo not found")

    @sessions.delete("/{session_id}/photos/{photo_id}", status_code=204)
    def delete_photo_permanently(session_id: str, photo_id: int):
        with connect(path, write=True) as db:
            row = db.execute(
                "SELECT trashed_at, purged_at FROM photos WHERE user_id = ? AND id = ?", (session_id, photo_id),
            ).fetchone()
            if row is None:
                raise HTTPException(404, "Photo not found")
            if row["purged_at"] is not None:
                return
            if row["trashed_at"] is None:
                raise HTTPException(409, "Move the photo to Recently Deleted first")
            db.execute("UPDATE photos SET working = X'', thumbnail = X'', purged_at = ? WHERE id = ?",
                       (timestamp(), photo_id))
            db.execute("DELETE FROM photo_features WHERE photo_id = ?", (photo_id,))
            db.execute("DELETE FROM photo_embeddings WHERE photo_id = ?", (photo_id,))

    @sessions.post("/{session_id}/runs", status_code=201)
    def analyze(session_id: str, selection: Selection):
        photo_ids = selection.photo_ids
        if len(set(photo_ids)) != len(photo_ids):
            raise HTTPException(422, "Select each photo only once")
        text = selection.prompt.strip()
        prompt = parse_prompt(text)
        shortlist_count = min(selection.shortlist_count, len(photo_ids))
        slots = ",".join("?" for _ in photo_ids)

        embeddings = {}
        pending_images = []
        with connect(path) as db:
            user_exists(db, session_id)
            current = profile(db, session_id)
            note = preference_note(db, session_id)
            rows = db.execute(
                f"""SELECT {PHOTO_FIELDS}, f.lap_var_p90, f.s_sharp, f.mean_luma, f.clip_lo,
                           f.clip_hi, f.dhash FROM photos p
                    JOIN photo_features f ON f.photo_id = p.id AND f.algo_version = ?
                    WHERE p.user_id = ? AND p.trashed_at IS NULL AND p.purged_at IS NULL AND p.id IN ({slots})""",
                (PHOTO_FEATURE_VERSION, session_id, *photo_ids),
            ).fetchall()
            if len(rows) != len(photo_ids):
                raise HTTPException(422, "Select photos from the current session library")
            if text or note:
                vectors = db.execute(
                    f"""SELECT photo_id, embedding FROM photo_embeddings WHERE model_version = ?
                        AND photo_id IN ({slots})""", (MODEL_VERSION, *photo_ids),
                )
                embeddings = {row["photo_id"]: np.frombuffer(row["embedding"], dtype=EMBEDDING_DTYPE) for row in vectors}
                missing = sorted(set(photo_ids) - embeddings.keys())
                if missing:
                    missing_slots = ",".join("?" for _ in missing)
                    pending_images = db.execute(
                        f"SELECT id, working FROM photos WHERE id IN ({missing_slots}) ORDER BY id", missing,
                    ).fetchall()

        new_embeddings = {}
        relevance = {}
        if text or note:
            try:
                model = load_prompt_model()
            except PromptModelUnavailable as error:
                raise HTTPException(503, str(error)) from error
            new_vectors = model.embed_photos([row["working"] for row in pending_images])
            new_embeddings = {row["id"]: vector for row, vector in zip(pending_images, new_vectors, strict=True)}
            embeddings.update(new_embeddings)
            ordered_ids = sorted(photo_ids)
            scores = model.match([embeddings[photo_id] for photo_id in ordered_ids], text, note)
            relevance = dict(zip(ordered_ids, scores.tolist(), strict=True))

        result = rank([dict(row) for row in rows], current["params"], prompt=prompt,
                      relevance=relevance, shortlist_count=shortlist_count)
        result.update(prompt=text, prompt_criteria=prompt.labels(), preference_note=note,
                      shortlist_count=shortlist_count, prompt_model=MODEL_VERSION if relevance else None)

        with connect(path, write=True) as db:
            user_exists(db, session_id)
            if len(library_photo_ids(db, session_id, photo_ids)) != len(photo_ids):
                raise HTTPException(409, "The library changed during analysis. Select the photos again.")
            db.executemany(
                "INSERT OR IGNORE INTO photo_embeddings VALUES (?, ?, ?)",
                [(photo_id, MODEL_VERSION, vector.tobytes()) for photo_id, vector in new_embeddings.items()],
            )
            run_id = db.execute(
                """INSERT INTO analysis_runs (user_id, algo_version, profile_version, params_json,
                   result_json, created_at) VALUES (?, ?, ?, ?, ?, ?)""",
                (session_id, ALGORITHM_VERSION, current["version"], json.dumps(current["params"]),
                 json.dumps(result), timestamp()),
            ).lastrowid
            return run_payload(db, find_run(db, session_id, run_id))

    @sessions.get("/{session_id}/runs")
    def list_runs(session_id: str):
        with connect(path) as db:
            user_exists(db, session_id)
            rows = db.execute(
                """SELECT id, created_at, confirmed_at, profile_version,
                   json_array_length(result_json, '$.delete_candidates') AS suggestion_count
                   FROM analysis_runs WHERE user_id = ? ORDER BY id DESC""", (session_id,),
            ).fetchall()
        return {"runs": [dict(row) for row in rows]}

    @sessions.get("/{session_id}/runs/{run_id}")
    def get_run(session_id: str, run_id: int):
        with connect(path) as db:
            return run_payload(db, find_run(db, session_id, run_id))

    @sessions.post("/{session_id}/runs/{run_id}/decisions")
    def save_decision(session_id: str, run_id: int, decision: Decision):
        if decision.action == "delete" and decision.reason is not None:
            raise HTTPException(422, "Keep reasons only apply to keep decisions")
        with connect(path, write=True) as db:
            run = find_run(db, session_id, run_id)
            decisions = active_decisions(db, run_id)
            current = profile(db, session_id)
            existing = next((row for row in decisions if row["photo_id"] == decision.photo_id), None)
            if existing is not None:
                if any(existing[key] != value for key, value in decision.model_dump().items()):
                    raise HTTPException(409, "Undo the previous decision before changing it")
                return {"decision": decision_payload(existing), "profile": current, "run": run_payload(db, run)}
            if run["confirmed_at"] is not None:
                raise HTTPException(409, "Run has already been confirmed")
            result = json.loads(run["result_json"])
            if decision.photo_id not in result["delete_candidates"]:
                raise HTTPException(422, "Photo is not in this review deck")
            if not library_photo_ids(db, session_id, [decision.photo_id]):
                raise HTTPException(409, "This photo has already been removed from the library")
            entry = next(item for item in result["photos"] if item["photo_id"] == decision.photo_id)
            position = len(decisions) + 1
            decision_id = db.execute(
                """INSERT INTO decisions (run_id, photo_id, position, action, reason, opened_why,
                   ms_to_decide, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, decision.photo_id, position, decision.action, decision.reason,
                 decision.opened_why, decision.ms_to_decide, timestamp()),
            ).lastrowid
            db.execute("UPDATE analysis_runs SET undo_floor = MAX(undo_floor, ?) WHERE id = ?",
                       (position - 5, run_id))
            if decision.reason != "sentimental":
                features = entry["model_features"]
                params = learn(current["params"], features, decision.action)
                current = save_profile(db, session_id, "swipe", params, {
                    "decision_id": decision_id, "features": features,
                })
            row = db.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
            return {"decision": decision_payload(row), "profile": current,
                    "run": run_payload(db, find_run(db, session_id, run_id))}

    @sessions.post("/{session_id}/runs/{run_id}/decisions/{decision_id}/undo")
    def undo_decision(session_id: str, run_id: int, decision_id: int):
        with connect(path, write=True) as db:
            run = find_run(db, session_id, run_id)
            decision = db.execute("SELECT * FROM decisions WHERE run_id = ? AND id = ?",
                                  (run_id, decision_id)).fetchone()
            if decision is None:
                raise HTTPException(404, "Decision not found")
            if decision["undone_at"] is not None:
                return {"profile": profile(db, session_id), "run": run_payload(db, run)}
            decisions = active_decisions(db, run_id)
            if (run["confirmed_at"] or len(decisions) <= run["undo_floor"]
                    or decisions[-1]["id"] != decision_id):
                raise HTTPException(409, "Only the last five decisions can be undone in reverse order")
            db.execute("UPDATE decisions SET undone_at = ? WHERE id = ?", (timestamp(), decision_id))
            current = profile(db, session_id)
            if decision["reason"] != "sentimental":
                current = save_profile(db, session_id, "undo", replay_profile(db, session_id))
            return {"profile": current, "run": run_payload(db, run)}

    @sessions.post("/{session_id}/runs/{run_id}/confirm")
    def confirm_review(session_id: str, run_id: int):
        with connect(path, write=True) as db:
            run = find_run(db, session_id, run_id)
            if run["confirmed_at"] is not None:
                return run_payload(db, run)
            result = json.loads(run["result_json"])
            decisions = active_decisions(db, run_id)
            available = library_photo_ids(db, session_id, result["delete_candidates"])
            if available - {decision["photo_id"] for decision in decisions}:
                raise HTTPException(409, "Finish reviewing the deck before confirming")
            deleted = review_summary(result, decisions)["delete_photo_ids"]
            confirmed_at = timestamp()
            for photo_id in (photo_id for photo_id in deleted if photo_id in available):
                updated = db.execute(
                    """UPDATE photos SET trashed_at = ? WHERE id = ?
                       AND user_id = ? AND is_favorite = 0 AND NOT EXISTS (
                           SELECT 1 FROM decisions WHERE photo_id = ? AND reason = 'sentimental'
                           AND undone_at IS NULL)""",
                    (confirmed_at, photo_id, session_id, photo_id),
                )
                if updated.rowcount == 0:
                    raise HTTPException(409, f"Photo {photo_id} is protected and cannot be moved to Recently Deleted")
            db.execute("UPDATE analysis_runs SET confirmed_at = ? WHERE id = ?", (confirmed_at, run_id))
            return run_payload(db, find_run(db, session_id, run_id))

    @sessions.put("/{session_id}/runs/{run_id}/study")
    def save_study(session_id: str, run_id: int, study: Study):
        with connect(path, write=True) as db:
            result = json.loads(find_run(db, session_id, run_id)["result_json"])
            allowed = {entry["photo_id"] for entry in result["photos"]}
            picks = set(study.photo_ids)
            if len(picks) != len(study.photo_ids) or not picks <= allowed:
                raise HTTPException(422, "Study picks must be distinct photos included in this run")
            db.execute(
                """INSERT INTO studies VALUES (?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET
                   manual_duration_ms = excluded.manual_duration_ms,
                   shortlist_duration_ms = excluded.shortlist_duration_ms, ease_rating = excluded.ease_rating""",
                (run_id, study.manual_duration_ms, study.shortlist_duration_ms, study.ease_rating),
            )
            db.execute("DELETE FROM study_picks WHERE run_id = ?", (run_id,))
            db.executemany("INSERT INTO study_picks VALUES (?, ?)", [(run_id, photo_id) for photo_id in sorted(picks)])
        return study

    @sessions.get("/{session_id}/runs/{run_id}/metrics")
    def study_metrics(session_id: str, run_id: int):
        with connect(path) as db:
            result = json.loads(find_run(db, session_id, run_id)["result_json"])
            decisions = active_decisions(db, run_id)
            study = db.execute("SELECT * FROM studies WHERE run_id = ?", (run_id,)).fetchone()
            picks = {row[0] for row in db.execute("SELECT photo_id FROM study_picks WHERE run_id = ?", (run_id,))}
        borderline = {entry["photo_id"] for entry in result["photos"] if entry["borderline"]}
        flagged = set(result["delete_candidates"]) - borderline
        flagged_decisions = [row for row in decisions if row["photo_id"] in flagged]
        recalled = len(picks.intersection(result["shortlist"][:DEFAULT_SHORTLIST_COUNT]))
        false_flags = len(picks.intersection(result["delete_candidates"]))
        return {
            "decisions": len(decisions), "opened_why": sum(row["opened_why"] for row in decisions),
            "agreement_rate": sum(row["action"] == "delete" for row in flagged_decisions) / len(flagged_decisions)
            if flagged_decisions else None,
            "median_ms_to_decide": median(row["ms_to_decide"] for row in decisions) if decisions else None,
            "deck_duration_ms": sum(row["ms_to_decide"] for row in decisions) if decisions else None,
            "manual_picks": len(picks), "recalled_picks": recalled, "false_flags": false_flags,
            "recall_at_15": recalled / len(picks) if picks else None,
            "false_delete_rate": false_flags / len(picks) if picks else None,
            "study": dict(study) if study else None,
        }

    app.include_router(sessions)
    return app


app = create_app()
