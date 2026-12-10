# Photo Bomb

<p align="center">
  <img src="docs/assets/2.png" alt="Photo Bomb logo" width="160">
</p>

A mobile-first web prototype that helps you narrow a large set of photos down to the ones you care about. You pick some photos, tap the sparkle button, and the app suggests photos to delete (blurry, too dark, near-duplicates). You swipe to keep or delete each one and tap a card to see why it was suggested.

[Project story and design process](https://ucla-cs188-fall26.github.io/photobomb/)

The backend ranks photos by sharpness, exposure, and duplicate grouping. Quiz answers and swipes update a participant's preferences. The website sends uploaded photos to the local backend and displays the real results.

**Photo Bomb manages app copies.** You can move them to Recently Deleted, restore them, or permanently remove the stored images from Photo Bomb. Use your device’s photo library to manage the originals.

## What's in this repo

```
frontend/   React + Vite + Tailwind CSS (the app you see)
backend/    Python + FastAPI (photo scoring, duplicate grouping, preferences, SQLite)
```

## Requirements

| Tool | Version | Check with |
| --- | --- | --- |
| Node.js | 20 or newer | `node -v` |
| Python | 3.12 to 3.14 | `python3 --version` |
| Git | any recent version | `git --version` |

No accounts, API keys, or paid services are needed. Everything runs on your computer.

## Run the backend

From the repository root, run the following commands.

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python setup_prompt_model.py
uvicorn main:app --reload
```

The [health endpoint](http://127.0.0.1:8000/health) returns `{"status":"ok"}`. Open [interactive API docs](http://127.0.0.1:8000/docs) to try the workflow.

On startup, the backend creates `backend/app.db`. Set `PHOTO_BOMB_DB` to use a different database file. Photo processing runs locally. The database holds JPEG working copies and thumbnails, versioned scores and preferences, review decisions, and optional study data. Keep the session ID private because it grants access to the session. `DELETE /api/sessions/{session_id}` removes the participant's records and image copies after a session.

The setup script downloads the pinned [CLIP model](https://huggingface.co/Xenova/clip-vit-base-patch32) once into `backend/.models/`. Prompt matching runs locally from those files. The backend caches image embeddings with the participant's library so future prompts can reuse them.

### Try the API workflow

Create a session with `POST /api/sessions`. Use the returned ID in `/api/sessions/{session_id}`. The paths below are relative to that session.

| Step | Endpoint | Request and result |
| --- | --- | --- |
| Set preferences | `POST /quiz`, `PUT /preference-note` | Save quiz choices and an optional `note` describing your usual photo preferences. `PATCH /profile` supports manual adjustments. |
| Add photos | `POST /photos` | Send photos as repeated multipart `files` fields. The library endpoint returns IDs, thumbnail URLs, and review image URLs. `PATCH /photos/{photo_id}` sets favorites. |
| Analyze a selection | `POST /runs` | Send up to 100 library `photo_ids`. Optionally send a `prompt` such as `bright, sharp photos` and a `shortlist_count`. The response includes scores, explanations, and ordered ID lists in `result.delete_candidates` and `result.shortlist`. `result.photos` contains the per-photo details, including the `keeper_photo_id` for a duplicate. |
| Review cards | `POST /runs/{run_id}/decisions` | Send `photo_id`, `action` (`keep` or `delete`), and `ms_to_decide`. You can include `opened_why` and a keep `reason` (`sentimental` or `like_it`). The response includes the latest profile and staged summary. |
| Undo | `POST /runs/{run_id}/decisions/{decision_id}/undo` | Reverses up to five swipes in reverse order and replays preference updates. |
| Confirm and restore | `POST /runs/{run_id}/confirm` | Moves staged deletions to `GET /photos?album=recently-deleted` once the deck is reviewed. Use `POST /photos/{photo_id}/restore` to put a copy back in the library. Byte totals refer to the selected source files. |
| Delete directly | `POST /photos/trash`, `DELETE /photos/{photo_id}` | Send selected `photo_ids` to move them to Recently Deleted. Use the delete endpoint to permanently remove a copy from that album. |
| Record study picks | `PUT /runs/{run_id}/study` | Send up to ten manual `photo_ids`. `GET /runs/{run_id}/metrics` returns recall, false-delete rate, agreement, and decision timing. |

Use `GET /runs` to find saved runs and `GET /runs/{run_id}` to resume one. Each run records its algorithm and profile versions. The delete deck can include low-confidence probe cards marked `borderline`. They count toward deck exposure in the study's false-delete rate and are excluded from agreement with delete suggestions.

### Score a local photo set and run backend tests

Run these commands from `backend/` with the virtual environment active.

```bash
python score_photos.py /path/to/photos/*.jpg
pip install -r requirements-dev.txt
python -m unittest -v
```

### Test real scoring on the website

Leave the backend running on port 8000. From the repository root, start the frontend in a second terminal.

```bash
cd frontend
npm install
npm run dev
```

Open the address Vite prints, usually [http://localhost:5173](http://localhost:5173).

1. Complete or skip the preference quiz. An empty library starts with 30 demo photos, including the full original gallery and a duplicate copy for testing. Tap **Select**, then **Select all** to try them, or use **Add photos** to upload JPEGs or HEICs.
2. Open **Preferences** to describe what you usually like. Your written preferences and quiz choices carry over between runs. Tap the blue sparkle button, choose a shortlist size, and describe what you want this time in your own words, such as `the best-looking photos for my travel Instagram post`.
3. Tap **Analyze photos**. Cleanup suggestions open automatically in **Review Photos**, where **All scores** shows the measurements behind them. Return to the library to open **Prompt picks** or **Best N**. The shortlist balances visual matches from the selected images with photo quality and your saved preferences.

   Each group of similar photos takes one spot in the shortlist, so you may get fewer picks than requested. Cleanup follows your quiz's retention choice. Exact copies share a single spot when counting how many versions to keep.
4. Swipe or use the buttons to make decisions. Finish the review to confirm any moves to **Recently Deleted**. That album has a **Restore** action.
5. To delete without analysis, choose **Select**, pick photos, and tap **Delete**. Open **Recently Deleted** and choose **Delete permanently** to remove a stored copy from Photo Bomb.

Vite forwards `/api` requests to `http://127.0.0.1:8000`. Set `PHOTO_BOMB_API_TARGET` when starting Vite if the backend uses a different address.

## Tech stack

| Part | Tools |
| --- | --- |
| Frontend | React, Vite, Tailwind CSS, Lucide |
| Backend | Python, FastAPI, Uvicorn |
| Image analysis | OpenCV, NumPy, Pillow, pillow-heif |
| Storage | SQLite |

## Final submission

The final system submission is on branch `main`, commit `e1629a9ffa594421d80206a3a9638d0204120f95`.

## Team

Sydney Vo
Tyler Kastenholz
