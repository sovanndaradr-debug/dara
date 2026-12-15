"""Tests for media_providers.py against fake AceData Cloud and APIPass servers on 127.0.0.1 (no credits).
Run: python -m unittest vo5-studio/test_media_providers.py   (standard library only)"""
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(__file__))
import media_providers as mp  # noqa: E402

CALLS = []


class Fake(BaseHTTPRequestHandler):
    """One server plays both providers, routed by path."""
    pending = False
    fail = False
    null_task = False
    auth_error = False

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _cloudflare_blocks(self):
        # Cloudflare in front of APIPass answers 403 "error code: 1010" to the default urllib agent.
        if self.headers.get("User-Agent", "").startswith("Python-urllib"):
            body = b"error code: 1010"
            self.send_response(403)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return True
        return False

    def do_GET(self):
        if self._cloudflare_blocks():
            return
        url = urlparse(self.path)
        CALLS.append(("GET", url.path, parse_qs(url.query), self.headers.get("Authorization")))
        if url.path == "/api/v1/jobs/recordInfo":
            tid = parse_qs(url.query)["taskId"][0]
            if Fake.fail:
                return self._json(200, {"code": 200, "data": {"taskId": tid, "state": "fail",
                                                             "failCode": "GENERATION_FAILED", "failMsg": "policy"}})
            if Fake.pending:
                return self._json(200, {"code": 200, "data": {"taskId": tid, "state": "generating"}})
            result = json.dumps({"resultUrls": [f"https://cdn.apipass.dev/results/{tid}.out"]})
            return self._json(200, {"code": 200, "data": {"taskId": tid, "state": "success", "resultJson": result}})
        self._json(404, {"code": 404, "msg": "not found"})

    def do_POST(self):
        if self._cloudflare_blocks():
            return
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        CALLS.append(("POST", self.path, payload, self.headers.get("Authorization")))
        if Fake.auth_error:
            return self._json(401, {"error": {"code": "invalid_token", "message": "The token is invalid"}})
        if self.path == "/api/v1/jobs/createTask":
            return self._json(200, {"code": 200, "message": "success", "data": {"taskId": "task_123"}})
        if self.path in ("/veo/videos", "/nano-banana/images"):
            return self._json(200, {"success": True, "task_id": "ace-1"})
        if self.path in ("/veo/tasks", "/nano-banana/tasks"):
            if Fake.null_task:
                return self._json(200, None)
            key = "video_url" if self.path == "/veo/tasks" else "image_url"
            if Fake.fail:
                return self._json(200, {"id": payload["id"], "response": {
                    "success": False, "error": {"code": "api_error", "message": "content blocked"}}})
            state = "processing" if Fake.pending else "succeeded"
            url = "" if Fake.pending else f"https://cdn.acedata.cloud/{payload['id']}"
            return self._json(200, {"id": payload["id"], "response": {
                "success": True, "task_id": payload["id"], "data": [{"id": "x", "state": state, key: url}]}})
        self._json(404, {"error": {"code": "no_api", "message": "no api"}})


SERVER = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
BASE = f"http://127.0.0.1:{SERVER.server_address[1]}"
threading.Thread(target=SERVER.serve_forever, daemon=True).start()


def client(provider, **kw):
    return mp.MediaClient(provider=provider, api_key="test-key", base_url=BASE, **kw)


class Base(unittest.TestCase):
    def setUp(self):
        CALLS.clear()
        Fake.pending = Fake.fail = Fake.null_task = Fake.auth_error = False


class AceDataTests(Base):
    def test_text_to_video_payload_and_result(self):
        job = client("acedata").create_video("រាជវាំងអង្គរ ព្រលឹម", aspect_ratio="9:16")
        self.assertEqual(job, {"ok": True, "task_id": "ace-1", "error": ""})
        method, path, payload, auth = CALLS[0]
        self.assertEqual((method, path, auth), ("POST", "/veo/videos", "Bearer test-key"))
        self.assertEqual(payload["action"], "text2video")
        self.assertEqual(payload["model"], "veo31-lite")
        self.assertEqual(payload["aspect_ratio"], "9:16")
        self.assertTrue(payload["async"])
        self.assertNotIn("image_urls", payload)
        res = client("acedata").retrieve("video", "ace-1")
        self.assertEqual(res, {"state": "succeeded", "urls": ["https://cdn.acedata.cloud/ace-1"], "error": ""})
        self.assertEqual(CALLS[-1][2], {"action": "retrieve", "id": "ace-1"})

    def test_first_frame_makes_image2video(self):
        client("acedata").create_video("motion", image_urls=["https://x/a.jpg"])
        self.assertEqual(CALLS[0][2]["action"], "image2video")
        self.assertEqual(CALLS[0][2]["image_urls"], ["https://x/a.jpg"])

    def test_image_generate_and_edit(self):
        client("acedata").create_image("ប្រាសាទ", aspect_ratio="1:1", resolution="2K")
        self.assertEqual(CALLS[0][1], "/nano-banana/images")
        self.assertEqual(CALLS[0][2]["action"], "generate")
        self.assertEqual(CALLS[0][2]["model"], "nano-banana-2.1")
        client("acedata").create_image("edit", image_urls=["https://x/a.jpg"])
        self.assertEqual(CALLS[1][2]["action"], "edit")
        res = client("acedata").retrieve("image", "ace-1")
        self.assertEqual(res["urls"], ["https://cdn.acedata.cloud/ace-1"])
        self.assertEqual(CALLS[-1][1], "/nano-banana/tasks")

    def test_pending_null_and_failed(self):
        Fake.pending = True
        self.assertEqual(client("acedata").retrieve("video", "t")["state"], "pending")
        Fake.pending, Fake.null_task = False, True
        self.assertEqual(client("acedata").retrieve("video", "t")["state"], "pending")
        Fake.null_task, Fake.fail = False, True
        res = client("acedata").retrieve("video", "t")
        self.assertEqual(res["state"], "failed")
        self.assertIn("content blocked", res["error"])

    def test_bad_key_is_reported_not_raised(self):
        Fake.auth_error = True
        job = client("acedata").create_video("x")
        self.assertFalse(job["ok"])
        self.assertIn("invalid", job["error"])


class APIPassTests(Base):
    def test_video_payload_maps_ratio_and_mode(self):
        job = client("apipass").create_video("Angkor dawn", aspect_ratio="16:9", duration=8,
                                             callback_url="https://vo5.app/cb")
        self.assertEqual(job, {"ok": True, "task_id": "task_123", "error": ""})
        method, path, payload, auth = CALLS[0]
        self.assertEqual((method, path, auth), ("POST", "/api/v1/jobs/createTask", "Bearer test-key"))
        self.assertEqual(payload["model"], "google/veo-3-1-fast")
        self.assertEqual(payload["channel"], "auto")
        self.assertEqual(payload["callBackUrl"], "https://vo5.app/cb")
        self.assertEqual(payload["input"], {"prompt": "Angkor dawn", "aspect_ratio": "LANDSCAPE",
                                            "video_generate_type": "text_to_video", "resolution": "720p",
                                            "duration": "8"})

    def test_frames_to_video_and_channel(self):
        client("apipass", channel="starter").create_video("x", aspect_ratio="9:16", image_urls=["a", "b"])
        payload = CALLS[0][2]
        self.assertEqual(payload["channel"], "starter")
        self.assertEqual(payload["input"]["video_generate_type"], "frames_to_video")
        self.assertEqual(payload["input"]["aspect_ratio"], "PORTRAIT")
        self.assertEqual(payload["input"]["images"], ["a", "b"])

    def test_image_payload(self):
        client("apipass").create_image("ប្រាសាទ", aspect_ratio="1:1", image_urls=["https://x/r.png"])
        payload = CALLS[0][2]
        self.assertEqual(payload["model"], "google/nano-banana-2-1")
        self.assertEqual(payload["input"]["image_input"], ["https://x/r.png"])
        self.assertEqual(payload["input"]["resolution"], "1K")

    def test_sends_named_user_agent(self):
        res = client("apipass").create_image("ប្រាសាទ")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["task_id"], "task_123")

    def test_record_success_pending_fail(self):
        res = client("apipass").retrieve("video", "task_123")
        self.assertEqual(res, {"state": "succeeded", "urls": ["https://cdn.apipass.dev/results/task_123.out"],
                               "error": ""})
        self.assertEqual(CALLS[-1][:3], ("GET", "/api/v1/jobs/recordInfo", {"taskId": ["task_123"]}))
        Fake.pending = True
        self.assertEqual(client("apipass").retrieve("video", "task_123")["state"], "pending")
        Fake.pending, Fake.fail = False, True
        res = client("apipass").retrieve("image", "task_123")
        self.assertEqual(res["state"], "failed")
        self.assertIn("GENERATION_FAILED", res["error"])

    def test_success_without_urls_is_not_success(self):
        res = mp.parse_apipass_record({"code": 200, "data": {"state": "success", "resultJson": "{}"}})
        self.assertEqual(res["state"], "failed")

    def test_suno_style_callback_shape(self):
        res = mp.parse_apipass_record({"code": 200, "data": {"state": "success", "resultJson": {
            "data": [{"id": "a", "audio_url": "https://cdn.apipass.dev/a.mp3"}]}}})
        self.assertEqual(res["urls"], ["https://cdn.apipass.dev/a.mp3"])


class ValidationTests(Base):
    def test_checks_before_any_request(self):
        cases = [
            (client("apipass").create_video("x", aspect_ratio="1:1"), "16:9"),
            (client("apipass").create_image("x", aspect_ratio="9:16"), "1:1"),
            (client("acedata").create_video("x", resolution="4k"), "4k"),
            (client("apipass").create_video("x", duration=5), "4, 6"),
            (client("acedata").create_video("x", image_urls=["a", "b", "c"]), "២"),
            (client("acedata").create_video("   "), "prompt"),
            (client("apipass", channel="cheap").create_video("x"), "APIPASS_CHANNEL"),
            (client("other").create_video("x"), "VO5_MEDIA_PROVIDER"),
        ]
        for job, needle in cases:
            self.assertFalse(job["ok"])
            self.assertIn(needle, job["error"])
        self.assertEqual(CALLS, [])

    def test_missing_key_names_the_env_var(self):
        saved = {k: os.environ.pop(k, None) for k in ("APIPASS_API_KEY", "ACEDATACLOUD_API_KEY", "SUNO_API_KEY")}
        try:
            self.assertIn("APIPASS_API_KEY", mp.MediaClient("apipass", base_url=BASE).create_image("x")["error"])
            self.assertIn("ACEDATACLOUD_API_KEY", mp.MediaClient("acedata", base_url=BASE).create_image("x")["error"])
            os.environ["SUNO_API_KEY"] = "suno-key"
            mp.MediaClient("acedata", base_url=BASE).create_image("x")
            self.assertEqual(CALLS[-1][3], "Bearer suno-key")
        finally:
            os.environ.pop("SUNO_API_KEY", None)
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v

    def test_provider_comes_from_env(self):
        os.environ["VO5_MEDIA_PROVIDER"] = "APIPass"
        try:
            self.assertEqual(mp.MediaClient(api_key="k", base_url=BASE).provider, "apipass")
        finally:
            del os.environ["VO5_MEDIA_PROVIDER"]
        self.assertEqual(mp.MediaClient(api_key="k", base_url=BASE).provider, "acedata")


if __name__ == "__main__":
    unittest.main()
