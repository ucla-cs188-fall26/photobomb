import json
import unittest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from PIL import Image

from analysis import duplicate_groups, ingest, rank
from database import DEFAULT_PARAMS, connect, learn
from main import DEMO_PHOTO_DIR, create_app
from prompt_model import prompt_model_ready


def photo_bytes(gray, *, format="JPEG", orientation=None):
    output = BytesIO()
    image = Image.new("RGB", (72, 48), (gray, gray, gray))
    if orientation:
        exif = image.getexif()
        exif[274] = orientation
        exif[36867] = "2026:11:12 10:00:00"
        exif[36881] = "-08:00"
        image.save(output, format=format, exif=exif)
    else:
        image.save(output, format=format)
    return output.getvalue()


def feature_row(photo_id, *, dhash=0, at=None, checksum=None, sharpness=0.8):
    return {
        "id": photo_id, "filename": f"photo-{photo_id}.jpg", "bytes": 100,
        "sha256": checksum or str(photo_id), "taken_at": at, "s_sharp": sharpness,
        "mean_luma": 0.45, "clip_lo": 0, "clip_hi": 0, "lap_var_p90": 10,
        "dhash": f"{dhash:016x}", "is_favorite": False, "is_protected": False,
    }


class ScoringTests(unittest.TestCase):
    def test_orientation_capture_time_and_heic(self):
        data = photo_bytes(100, orientation=6)
        photo = ingest(data)
        self.assertEqual((photo["width"], photo["height"]), (48, 72))
        self.assertEqual(photo["sha256"], sha256(data).hexdigest())
        self.assertEqual(photo["taken_at"], 1794506400)
        heic = ingest(photo_bytes(100, format="HEIF"))
        self.assertEqual((heic["width"], heic["height"]), (72, 48))
        self.assertAlmostEqual(heic["features"]["mean_luma"], 100 / 255, delta=0.02)

    def test_duplicate_thresholds_and_cluster_cap(self):
        first = feature_row(1, at=100)
        second = feature_row(2, at=220, dhash=1023)
        self.assertEqual(len(duplicate_groups([second, first])), 1)
        self.assertEqual(len(duplicate_groups([first, {**second, "taken_at": 221}])), 2)
        self.assertEqual(len(duplicate_groups([first, {**second, "taken_at": None}])), 2)
        self.assertEqual(len(duplicate_groups([first, {**second, "taken_at": None, "dhash": "3f"}])), 1)
        self.assertEqual(len(duplicate_groups([first, {**second, "taken_at": 600, "sha256": "1"}])), 1)
        exact = [feature_row(i, checksum="same") for i in range(1, 15)]
        self.assertEqual(list(map(len, duplicate_groups(exact))), [14])
        near = [feature_row(i, dhash=i) for i in range(1, 15)]
        self.assertEqual(sorted(map(len, duplicate_groups(near))), [2, 12])

    def test_deterministic_deck_protects_winners_and_favorites(self):
        group = [feature_row(i, at=100, sharpness=0.35) for i in range(1, 4)]
        group[0]["s_sharp"] = 0.80
        group[2]["is_favorite"] = True
        isolated = {**feature_row(4, at=500, sharpness=0), "mean_luma": 0.10}
        photos = [*group, isolated]
        result = rank(photos, DEFAULT_PARAMS)
        self.assertEqual(json.dumps(result), json.dumps(rank(list(reversed(photos)), DEFAULT_PARAMS)))
        self.assertEqual(set(result["delete_candidates"]), {2, 4})
        self.assertEqual(result["shortlist"], [1, 4])
        duplicate = next(photo for photo in result["photos"] if photo["photo_id"] == 2)
        self.assertEqual(duplicate["keeper_photo_id"], 1)
        self.assertEqual(duplicate["reason_details"][0]["code"], "duplicate")
        keep_two = rank(photos, {**DEFAULT_PARAMS, "keep_per_cluster": 2})
        self.assertEqual(keep_two["delete_candidates"], [4])

    def test_clean_duplicates_are_reviewed_and_shortlist_picks_stay_distinct(self):
        photos = [
            feature_row(1, checksum="a", sharpness=1),
            feature_row(2, checksum="a", sharpness=1),
            feature_row(3, checksum="b", dhash=1, sharpness=1),
            feature_row(4, checksum="c", dhash=2**64 - 1, sharpness=1),
        ]
        relevance = {1: 0.8, 2: 0.95, 3: 1.0, 4: 0.7}

        result = rank(photos, DEFAULT_PARAMS, relevance=relevance, shortlist_count=4)
        self.assertEqual(result["shortlist"], [3, 4])
        self.assertEqual(set(result["delete_candidates"]), {2, 3})
        entries = {entry["photo_id"]: entry for entry in result["photos"]}
        self.assertTrue(all(entries[i]["d_score"] < DEFAULT_PARAMS["tau"] for i in (2, 3)))
        self.assertEqual(entries[2]["keeper_photo_id"], 1)

        keep_two = rank(photos, {**DEFAULT_PARAMS, "keep_per_cluster": 2})
        self.assertEqual(keep_two["delete_candidates"], [2])
        keep_all = rank(photos, {**DEFAULT_PARAMS, "keep_per_cluster": None})
        self.assertEqual(keep_all["delete_candidates"], [])
        self.assertEqual(keep_all["shortlist"], [1, 4])


class APITests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.path = Path(temp) / "test.db"
        self.client = self.enterContext(TestClient(create_app(self.path)))
        self.session = self.client.post("/api/sessions").json()
        self.prefix = f"/api/sessions/{self.session['id']}"

    def upload(self, files):
        response = self.client.post(f"{self.prefix}/photos", files=[
            ("files", (name, data, "image/jpeg")) for name, data in files
        ])
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["photos"]

    def analyze(self, photos):
        response = self.client.post(f"{self.prefix}/runs", json={"photo_ids": photos})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_end_to_end_delayed_delete_and_replay(self):
        quiz = self.client.post(f"{self.prefix}/quiz", json={"cleanup": "aggressive", "lighting": "brighter"})
        self.assertEqual(quiz.status_code, 200, quiz.text)
        quiz_params = quiz.json()["params"]
        dark = photo_bytes(12)
        photos = self.upload([("a.jpg", dark), ("b.jpg", dark), ("c.jpg", dark)])
        ids = [photo["id"] for photo in photos]
        thumbnail = self.client.get(photos[0]["thumbnail_url"])
        self.assertEqual(thumbnail.headers["content-type"], "image/jpeg")
        run = self.analyze(ids)
        self.assertEqual(run["result"], self.analyze(ids[::-1])["result"])
        self.assertEqual(run["result"]["delete_candidates"], ids[1:])
        key = f"{self.prefix}/runs/{run['id']}"
        self.assertEqual(self.client.post(f"{key}/confirm").status_code, 409)

        keep_body = {"photo_id": ids[1], "action": "keep", "opened_why": True, "ms_to_decide": 1200}
        first = self.client.post(f"{key}/decisions", json=keep_body).json()
        self.assertLess(first["profile"]["params"]["w_exp"], quiz_params["w_exp"])
        self.assertEqual(self.client.post(f"{key}/decisions", json=keep_body).json()["profile"], first["profile"])
        undone = self.client.post(f"{key}/decisions/{first['decision']['id']}/undo").json()
        self.assertEqual(undone["profile"]["params"], quiz_params)

        sentimental = self.client.post(f"{key}/decisions", json={**keep_body, "reason": "sentimental"}).json()
        self.assertEqual(sentimental["profile"], undone["profile"])
        self.assertNotIn(ids[1], self.analyze(ids)["result"]["delete_candidates"])
        delete_body = {"photo_id": ids[2], "action": "delete", "opened_why": False, "ms_to_decide": 600}
        delete = self.client.post(f"{key}/decisions", json=delete_body).json()
        self.assertEqual(delete["run"]["summary"]["delete_count"], 1)
        self.assertEqual(len(self.client.get(f"{self.prefix}/photos").json()["photos"]), 3)

        self.assertEqual(self.client.put(f"{key}/study", json={"photo_ids": ids[:2], "ease_rating": 4}).status_code, 200)
        stats = self.client.get(f"{key}/metrics").json()
        self.assertEqual(stats["recall_at_15"], 0.5)
        self.assertEqual(stats["false_delete_rate"], 0.5)
        self.assertEqual(stats["median_ms_to_decide"], 900)
        self.assertEqual(stats["agreement_rate"], 0.5)
        self.assertEqual(stats["opened_why"], 1)

        confirmed = self.client.post(f"{key}/confirm").json()
        self.assertIsNotNone(confirmed["confirmed_at"])
        deleted = self.client.get(f"{self.prefix}/photos?album=recently-deleted").json()["photos"]
        self.assertEqual([photo["id"] for photo in deleted], [ids[2]])
        self.assertEqual(self.client.post(f"{key}/decisions/{delete['decision']['id']}/undo").status_code, 409)
        self.assertEqual(self.client.post(f"{self.prefix}/photos/{ids[2]}/restore").status_code, 204)
        self.assertEqual(self.client.post(f"{key}/confirm").json(), confirmed)
        self.assertEqual(len(self.client.get(f"{self.prefix}/photos").json()["photos"]), 3)

        with TestClient(create_app(self.path)) as reopened:
            self.assertEqual(reopened.get(key).json(), confirmed)
            self.assertEqual(reopened.delete(self.prefix).status_code, 204)
            self.assertEqual(reopened.get(photos[0]["image_url"]).status_code, 404)
            self.assertEqual(reopened.get(key).status_code, 404)

    def test_undo_replays_later_swipes_and_manual_updates(self):
        dark = photo_bytes(11)
        ids = [photo["id"] for photo in self.upload([(f"{i}.jpg", dark) for i in range(7)])]
        first_run = self.analyze(ids)
        second_run = self.analyze(ids)
        first_key = f"{self.prefix}/runs/{first_run['id']}/decisions"
        second_key = f"{self.prefix}/runs/{second_run['id']}/decisions"
        first = self.client.post(first_key, json={"photo_id": ids[1], "action": "keep", "ms_to_decide": 1}).json()
        self.client.patch(f"{self.prefix}/profile", json={"w_exp": 2.0})
        second = self.client.post(second_key, json={"photo_id": ids[2], "action": "delete", "ms_to_decide": 1}).json()
        entry = next(item for item in second["run"]["result"]["photos"] if item["photo_id"] == ids[2])
        expected = learn({**DEFAULT_PARAMS, "w_exp": 2.0}, entry["model_features"], "delete")
        undone = self.client.post(f"{first_key}/{first['decision']['id']}/undo").json()
        self.assertEqual(undone["profile"]["params"], expected)

        decisions = [self.client.post(first_key, json={"photo_id": photo_id, "action": "delete", "ms_to_decide": 1}).json()
                     for photo_id in ids[1:]]
        for decision in reversed(decisions[1:]):
            self.assertEqual(self.client.post(f"{first_key}/{decision['decision']['id']}/undo").status_code, 200)
        self.assertEqual(self.client.post(f"{first_key}/{decisions[0]['decision']['id']}/undo").status_code, 409)

    def test_invalid_batch_and_session_isolation(self):
        valid = photo_bytes(90)
        invalid = self.client.post(f"{self.prefix}/photos", files=[
            ("files", ("valid.jpg", valid, "image/jpeg")),
            ("files", ("bad.jpg", b"corrupt", "image/jpeg")),
        ])
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(self.client.get(f"{self.prefix}/photos").json()["photos"], [])
        photo = self.upload([("valid.jpg", valid)])[0]
        other = self.client.post("/api/sessions").json()["id"]
        self.assertEqual(self.client.get(photo["image_url"].replace(self.session["id"], other)).status_code, 404)
        self.assertEqual(self.client.post(f"/api/sessions/{other}/runs", json={"photo_ids": [photo["id"]]}).status_code, 422)

    def test_demo_photos_seed_once_and_use_real_scoring(self):
        demo_url = f"{self.prefix}/photos/demo"
        response = self.client.post(demo_url)
        self.assertEqual(response.status_code, 200, response.text)
        photos = response.json()["photos"]
        self.assertEqual(len(photos), 30)
        self.assertEqual(self.client.post(demo_url).json()["photos"], photos)
        self.assertEqual(self.client.get(f"{self.prefix}/photos").json()["photos"], photos)

        result = self.analyze([photo["id"] for photo in photos])["result"]
        self.assertEqual(len(result["photos"]), 30)
        self.assertEqual(len(result["shortlist"]), 15)
        by_name = {photo["filename"]: photo["id"] for photo in photos}
        original = by_name["Among the pines.jpg"]
        duplicate = by_name["Copy of Among the pines.jpg"]
        self.assertIn(duplicate, result["delete_candidates"])
        entries = {entry["photo_id"]: entry for entry in result["photos"]}
        self.assertEqual(entries[original]["cluster_id"], entries[duplicate]["cluster_id"])
        self.assertEqual(len({entries[i]["cluster_id"] for i in result["shortlist"]}), 15)

    @unittest.skipUnless(prompt_model_ready(), "Run setup_prompt_model.py to install the local vision model")
    def test_prompt_controls_shortlist_size_order_and_filename_matches(self):
        photos = self.client.post(f"{self.prefix}/photos/demo").json()["photos"]
        selection = {"photo_ids": [photo["id"] for photo in photos], "shortlist_count": 4}
        runs_url = f"{self.prefix}/runs"
        bright = self.client.post(runs_url, json={**selection, "prompt": "Bright photos"})
        dark = self.client.post(runs_url, json={**selection, "prompt": "Dark photos"})
        self.assertEqual(bright.status_code, 201, bright.text)
        self.assertEqual(dark.status_code, 201, dark.text)
        bright_run = bright.json()
        bright_result = bright_run["result"]
        dark_result = dark.json()["result"]
        luminance = {entry["photo_id"]: entry["metrics"]["mean_luma"] for entry in bright_result["photos"]}
        self.assertEqual(len(bright_result["shortlist"]), 4)
        self.assertEqual(len(dark_result["shortlist"]), 4)
        self.assertGreater(min(map(luminance.get, bright_result["shortlist"])),
                           max(map(luminance.get, dark_result["shortlist"])))
        self.assertEqual(bright_result["delete_candidates"], dark_result["delete_candidates"])
        self.assertEqual(self.client.get(f"{runs_url}/{bright_run['id']}").json()["result"], bright_result)

        filtered = self.client.post(runs_url, json={**selection, "prompt": 'Avoid duplicates named “pines”'})
        self.assertEqual(filtered.status_code, 201, filtered.text)
        self.assertEqual(len(filtered.json()["result"]["shortlist"]), 1)
        picked = filtered.json()["result"]["shortlist"][0]
        self.assertIn("pines", next(photo["filename"] for photo in photos if photo["id"] == picked))
        travel = self.client.post(runs_url, json={
            **selection, "prompt": "Just the best looking photos for my travel instagram post.",
        })
        self.assertEqual(travel.status_code, 201, travel.text)
        self.assertEqual(len(travel.json()["result"]["shortlist"]), 4)
        self.assertEqual(self.client.post(runs_url, json={**selection, "shortlist_count": 0}).status_code, 422)

    @unittest.skipUnless(prompt_model_ready(), "Run setup_prompt_model.py to install the local vision model")
    def test_written_preferences_and_open_ended_prompts_use_image_content(self):
        photos = self.upload([
            ("IMG-001.jpg", (DEMO_PHOTO_DIR / "coastline.jpg").read_bytes()),
            ("IMG-002.jpg", (DEMO_PHOTO_DIR / "among-the-pines.jpg").read_bytes()),
            ("IMG-003.jpg", (DEMO_PHOTO_DIR / "on-the-road.jpg").read_bytes()),
        ])
        note = "I usually prefer pine trees in a forest and nature trails."
        self.assertEqual(self.client.put(f"{self.prefix}/preference-note", json={"note": note}).status_code, 200)
        self.assertEqual(self.client.post(f"{self.prefix}/quiz", json={"lighting": "brighter"}).status_code, 200)
        saved = self.client.get(self.prefix).json()
        self.assertEqual(saved["preference_note"], note)
        self.assertEqual(saved["profile"]["params"]["mu_target"], 0.58)

        ids = [photo["id"] for photo in photos]
        usual = self.client.post(f"{self.prefix}/runs", json={"photo_ids": ids, "shortlist_count": 1}).json()
        ocean = self.client.post(f"{self.prefix}/runs", json={
            "photo_ids": ids, "shortlist_count": 1, "prompt": "This time pick a seascape with turquoise ocean water",
        }).json()
        self.assertEqual(usual["result"]["shortlist"], [ids[1]])
        self.assertEqual(ocean["result"]["shortlist"], [ids[0]])
        self.assertEqual(ocean["result"]["preference_note"], note)
        self.assertEqual(ocean["profile_version"], saved["profile"]["version"])

    def test_demo_library_expands_without_recreating_trashed_photos(self):
        image = (DEMO_PHOTO_DIR / "among-the-pines.jpg").read_bytes()
        original, old_copy, personal = self.upload([
            ("Among the pines.jpg", image), ("Among the pines (copy).jpg", image),
            ("my-photo.jpg", photo_bytes(90)),
        ])
        run = self.analyze([original["id"], old_copy["id"]])
        selected = run["result"]["delete_candidates"][0]
        run_url = f"{self.prefix}/runs/{run['id']}"
        self.assertEqual(self.client.post(f"{run_url}/decisions", json={
            "photo_id": selected, "action": "delete", "ms_to_decide": 100,
        }).status_code, 200)
        self.assertEqual(self.client.post(f"{run_url}/confirm").status_code, 200)

        demo_url = f"{self.prefix}/photos/demo"
        photos = self.client.post(demo_url).json()["photos"]
        self.assertEqual(len(photos), 31)
        self.assertIn(personal, photos)
        self.assertEqual({p["id"] for p in photos if p["sha256"] == original["sha256"]}, {original["id"], old_copy["id"]})
        self.assertEqual([p["id"] for p in photos if p["trashed_at"]], [selected])
        self.assertEqual(self.client.post(demo_url).json()["photos"], photos)

    def test_demo_photos_preserve_existing_uploads(self):
        existing = self.upload([("my-photo.jpg", photo_bytes(90))])
        response = self.client.post(f"{self.prefix}/photos/demo")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["photos"], existing)

    def test_confirmation_rolls_back_if_a_photo_became_protected(self):
        dark = photo_bytes(12)
        ids = [photo["id"] for photo in self.upload([(f"{i}.jpg", dark) for i in range(3)])]
        run = self.analyze(ids)
        key = f"{self.prefix}/runs/{run['id']}"
        for photo_id in ids[1:]:
            decision = self.client.post(f"{key}/decisions", json={
                "photo_id": photo_id, "action": "delete", "ms_to_decide": 10,
            })
            self.assertEqual(decision.status_code, 200, decision.text)
        self.assertEqual(self.client.patch(f"{self.prefix}/photos/{ids[-1]}",
                                           json={"is_favorite": True}).status_code, 200)
        self.assertEqual(self.client.post(f"{key}/confirm").status_code, 409)
        self.assertEqual(self.client.get(f"{self.prefix}/photos?album=recently-deleted").json()["photos"], [])

    def test_manual_delete_restores_or_permanently_removes_stored_copies(self):
        first, second = self.upload([("first.jpg", photo_bytes(60)), ("second.jpg", photo_bytes(100))])
        trash_url = f"{self.prefix}/photos/trash"
        purge_url = f"{self.prefix}/photos/{first['id']}"
        self.assertEqual(self.client.delete(purge_url).status_code, 409)
        self.assertEqual(self.client.post(trash_url, json={"photo_ids": [first["id"], 99999]}).status_code, 404)
        self.assertEqual(len(self.client.get(f"{self.prefix}/photos").json()["photos"]), 2)

        body = {"photo_ids": [first["id"], second["id"]]}
        trashed = self.client.post(trash_url, json=body)
        self.assertEqual(trashed.status_code, 200, trashed.text)
        self.assertEqual(self.client.post(trash_url, json=body).json(), trashed.json())
        self.assertEqual(self.client.get(first["image_url"]).status_code, 200)
        self.assertEqual(self.client.post(f"{self.prefix}/photos/{second['id']}/restore").status_code, 204)
        self.assertEqual(self.client.delete(purge_url).status_code, 204)
        self.assertEqual(self.client.delete(purge_url).status_code, 204)
        self.assertEqual(self.client.get(first["image_url"]).status_code, 404)
        self.assertEqual(self.client.get(first["thumbnail_url"]).status_code, 404)
        self.assertEqual(self.client.post(f"{purge_url}/restore").status_code, 404)
        self.assertEqual(self.client.get(f"{self.prefix}/photos?album=recently-deleted").json()["photos"], [])
        self.assertEqual(self.client.get(f"{self.prefix}/photos").json()["photos"], [second])
        with connect(self.path) as db:
            data = db.execute("SELECT working, thumbnail FROM photos WHERE id = ?", (first["id"],)).fetchone()
            self.assertEqual(tuple(data), (b"", b""))
            self.assertIsNone(db.execute("SELECT 1 FROM photo_features WHERE photo_id = ?", (first["id"],)).fetchone())

    def test_manual_deletion_removes_a_pending_ai_card_and_does_not_reseed_demo(self):
        demo_url = f"{self.prefix}/photos/demo"
        photos = self.client.post(demo_url).json()["photos"]
        run = self.analyze([photo["id"] for photo in photos])
        photo_id, *remaining = run["review_photo_ids"]
        self.assertEqual(self.client.post(f"{self.prefix}/photos/trash", json={"photo_ids": [photo_id]}).status_code, 200)
        run_url = f"{self.prefix}/runs/{run['id']}"
        updated = self.client.get(run_url).json()
        self.assertEqual(updated["review_photo_ids"], remaining)
        self.assertEqual(updated["result"]["delete_candidates"], run["review_photo_ids"])
        for remaining_id in remaining:
            self.assertEqual(self.client.post(f"{run_url}/decisions", json={
                "photo_id": remaining_id, "action": "keep", "ms_to_decide": 100,
            }).status_code, 200)
        self.assertEqual(self.client.post(f"{run_url}/confirm").status_code, 200)
        self.assertEqual(self.client.delete(f"{self.prefix}/photos/{photo_id}").status_code, 204)
        after = self.client.post(demo_url).json()["photos"]
        self.assertEqual(after, [photo for photo in photos if photo["id"] != photo_id])


if __name__ == "__main__":
    unittest.main()
