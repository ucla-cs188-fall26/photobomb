import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from analysis import clamp, delete_probability


DEFAULT_PARAMS = {
    "w_sharp": 3.0, "w_exp": 3.0, "w_dup": 2.5,
    "b": -3.5, "tau": 0.50, "mu_target": 0.50, "keep_per_cluster": 1,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS preference_notes (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    note TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS preference_profiles (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    source TEXT NOT NULL,
    params_json TEXT NOT NULL,
    changes_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, version)
);
CREATE TABLE IF NOT EXISTS quiz_responses (
    user_id TEXT NOT NULL,
    profile_version INTEGER NOT NULL,
    question_id TEXT NOT NULL,
    answer TEXT NOT NULL,
    PRIMARY KEY (user_id, profile_version, question_id),
    FOREIGN KEY (user_id, profile_version) REFERENCES preference_profiles(user_id, version)
        ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL,
    filename TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    taken_at INTEGER,
    thumbnail BLOB NOT NULL,
    working BLOB NOT NULL,
    is_favorite INTEGER NOT NULL DEFAULT 0,
    trashed_at TEXT,
    purged_at TEXT
);
CREATE INDEX IF NOT EXISTS photos_user ON photos(user_id, id);
CREATE TABLE IF NOT EXISTS photo_features (
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    algo_version TEXT NOT NULL,
    lap_var_p90 REAL NOT NULL,
    s_sharp REAL NOT NULL,
    mean_luma REAL NOT NULL,
    clip_lo REAL NOT NULL,
    clip_hi REAL NOT NULL,
    dhash TEXT NOT NULL,
    PRIMARY KEY (photo_id, algo_version)
);
CREATE TABLE IF NOT EXISTS photo_embeddings (
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    model_version TEXT NOT NULL,
    embedding BLOB NOT NULL,
    PRIMARY KEY (photo_id, model_version)
);
CREATE TABLE IF NOT EXISTS analysis_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    algo_version TEXT NOT NULL,
    profile_version INTEGER NOT NULL,
    params_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    confirmed_at TEXT,
    undo_floor INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (user_id, profile_version) REFERENCES preference_profiles(user_id, version)
        ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('keep', 'delete')),
    reason TEXT,
    opened_why INTEGER NOT NULL,
    ms_to_decide INTEGER NOT NULL,
    decided_at TEXT NOT NULL,
    undone_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS decisions_active_photo
    ON decisions(run_id, photo_id) WHERE undone_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS decisions_active_position
    ON decisions(run_id, position) WHERE undone_at IS NULL;
CREATE INDEX IF NOT EXISTS decisions_protection ON decisions(photo_id)
    WHERE reason = 'sentimental' AND undone_at IS NULL;
CREATE TABLE IF NOT EXISTS studies (
    run_id INTEGER PRIMARY KEY REFERENCES analysis_runs(id) ON DELETE CASCADE,
    manual_duration_ms INTEGER,
    shortlist_duration_ms INTEGER,
    ease_rating INTEGER
);
CREATE TABLE IF NOT EXISTS study_picks (
    run_id INTEGER NOT NULL REFERENCES studies(run_id) ON DELETE CASCADE,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    PRIMARY KEY (run_id, photo_id)
);
"""

PHOTO_FIELDS = """
    p.id, p.filename, p.sha256, p.bytes, p.width, p.height, p.taken_at,
    p.is_favorite, p.trashed_at, p.purged_at,
    EXISTS (SELECT 1 FROM decisions d WHERE d.photo_id = p.id
            AND d.reason = 'sentimental' AND d.undone_at IS NULL) AS is_protected
"""


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@contextmanager
def connect(path, *, write=False):
    db = sqlite3.connect(path, isolation_level=None, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA secure_delete = ON")
    try:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        if db.in_transaction:
            db.commit()
    finally:
        db.close()


def initialize(path):
    with connect(path, write=True) as db:
        db.executescript(SCHEMA)
    with connect(path, write=True) as db:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(photos)")}
        if "purged_at" not in columns:
            db.execute("ALTER TABLE photos ADD COLUMN purged_at TEXT")


def profile(db, user_id):
    row = db.execute(
        """SELECT version, source, params_json FROM preference_profiles
           WHERE user_id = ? ORDER BY version DESC LIMIT 1""", (user_id,),
    ).fetchone()
    return {"version": row["version"], "source": row["source"], "params": json.loads(row["params_json"])}


def save_profile(db, user_id, source, params, changes=None):
    version = db.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 FROM preference_profiles WHERE user_id = ?", (user_id,),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO preference_profiles VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, version, source, json.dumps(params), json.dumps(changes or {}), timestamp()),
    )
    return {"version": version, "source": source, "params": params}


def quiz_params(answers):
    params = DEFAULT_PARAMS.copy()
    lighting = {"brighter": 0.58, "neutral": 0.50, "darker": 0.40}
    sharpness = {"crisp": 1.3, "neutral": 1, "soft": 0.7}
    cleanup = {"careful": 0.65, "balanced": 0.50, "aggressive": 0.35}
    duplicates = {"best_only": 1, "top_two": 2, "keep_all": None}
    params["mu_target"] = lighting[answers.get("lighting", "neutral")]
    params["w_sharp"] = round(params["w_sharp"] * sharpness[answers.get("sharpness", "neutral")], 4)
    params["tau"] = cleanup[answers.get("cleanup", "balanced")]
    params["keep_per_cluster"] = duplicates[answers.get("duplicates", "best_only")]
    if params["keep_per_cluster"] is None:
        params["w_dup"] = 0.0
    return params


def apply_manual(params, changes):
    updated = {**params, **changes}
    if updated["keep_per_cluster"] is None:
        updated["w_dup"] = 0.0
    elif params["keep_per_cluster"] is None and "w_dup" not in changes:
        updated["w_dup"] = DEFAULT_PARAMS["w_dup"]
    return updated


def learn(params, features, action):
    features = features.copy()
    if params["keep_per_cluster"] is None:
        features["w_dup"] = 0
    step = 0.25 * (int(action == "delete") - delete_probability(params, features))
    updated = params.copy()
    for key, value in features.items():
        updated[key] = clamp(params[key] + step * value, 0, 6)
    updated["b"] = clamp(params["b"] + step, -6, 0)
    return updated


def replay_profile(db, user_id):
    baseline = db.execute(
        """SELECT version, params_json FROM preference_profiles WHERE user_id = ?
           AND source IN ('default', 'quiz') ORDER BY version DESC LIMIT 1""", (user_id,),
    ).fetchone()
    params = json.loads(baseline["params_json"])
    events = db.execute(
        """SELECT source, changes_json FROM preference_profiles WHERE user_id = ?
           AND version > ? AND source IN ('manual', 'swipe') ORDER BY version""",
        (user_id, baseline["version"]),
    ).fetchall()
    active_decisions = dict(db.execute(
        """SELECT d.id, d.action FROM decisions d JOIN analysis_runs r ON r.id = d.run_id
           WHERE r.user_id = ? AND d.undone_at IS NULL""", (user_id,),
    ))
    for event in events:
        changes = json.loads(event["changes_json"])
        if event["source"] == "manual":
            params = apply_manual(params, changes)
        elif changes["decision_id"] in active_decisions:
            params = learn(params, changes["features"], active_decisions[changes["decision_id"]])
    return params
