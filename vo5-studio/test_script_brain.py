"""Tests for script_brain.py against a fake Messages API on 127.0.0.1 (no credits).
Run: python -m unittest vo5-studio/test_script_brain.py   (needs: pip install anthropic)"""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(__file__))
import script_brain as sb  # noqa: E402

GOOD = """<scene>
EXT. ភ្នំខ្មោច - ព្រលឹម

ពុក (៥០) ឈរស្ងៀម។

ពុក
កូនអើយ។
</scene>
<box1>
Khmer folk ballad, tro sau, slow 68 BPM, grief
</box1>
<box2>
[Verse]
ពុកអើយ *រូបថតចាស់* .
</box2>
<notes>
- KhmerRouge: គ្មានទូរស័ព្ទ
</notes>"""

REQUESTS = []


class Fake(BaseHTTPRequestHandler):
    text = GOOD
    stop_reason = "end_turn"
    model = "claude-opus-5-5"
    status = 200
    stop_details = None

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        REQUESTS.append((self.path, dict(self.headers), body))
        if Fake.status != 200:
            out = json.dumps({"error": {"code": "api_not_allowed", "message": "This API key is restricted"}}).encode()
            self.send_response(Fake.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        msg = {"id": "msg_1", "type": "message", "role": "assistant", "model": Fake.model, "content": [],
               "stop_reason": None, "stop_sequence": None,
               "usage": {"input_tokens": 900, "output_tokens": 1, "cache_creation_input_tokens": 0,
                         "cache_read_input_tokens": 800}}
        delta = {"stop_reason": Fake.stop_reason, "stop_sequence": None}
        if Fake.stop_details:
            delta["stop_details"] = Fake.stop_details
        events = [
            ("message_start", {"type": "message_start", "message": msg}),
            ("content_block_start", {"type": "content_block_start", "index": 0,
                                     "content_block": {"type": "thinking", "thinking": "", "signature": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                     "delta": {"type": "signature_delta", "signature": "sig"}}),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ("content_block_start", {"type": "content_block_start", "index": 1,
                                     "content_block": {"type": "text", "text": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 1,
                                     "delta": {"type": "text_delta", "text": Fake.text[:40]}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 1,
                                     "delta": {"type": "text_delta", "text": Fake.text[40:]}}),
            ("content_block_stop", {"type": "content_block_stop", "index": 1}),
            ("message_delta", {"type": "message_delta", "delta": delta, "usage": {"output_tokens": 420}}),
            ("message_stop", {"type": "message_stop"}),
        ]
        for name, data in events:
            self.wfile.write(f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode())
        self.wfile.flush()


SERVER = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
BASE = f"http://127.0.0.1:{SERVER.server_address[1]}"
threading.Thread(target=SERVER.serve_forever, daemon=True).start()

ENV_KEYS = ("VO5_CLAUDE_API_KEY", "ACEDATACLOUD_API_KEY", "SUNO_API_KEY", "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN", "VO5_CLAUDE_PROVIDER", "VO5_KERNEL_PATH", "VO5_ERA_DNA_DIR",
            "VO5_CLAUDE_EFFORT", "VO5_CLAUDE_FALLBACKS", "VO5_CLAUDE_BASE_URL")


class Base(unittest.TestCase):
    def setUp(self):
        REQUESTS.clear()
        Fake.text, Fake.stop_reason, Fake.model, Fake.status, Fake.stop_details = (
            GOOD, "end_turn", "claude-opus-5-5", 200, None)
        self.saved = {k: os.environ.pop(k, None) for k in ENV_KEYS}
        os.environ["VO5_CLAUDE_API_KEY"] = "ace-key"
        os.environ["VO5_CLAUDE_BASE_URL"] = BASE

    def tearDown(self):
        for k in ENV_KEYS:
            os.environ.pop(k, None)
            if self.saved[k] is not None:
                os.environ[k] = self.saved[k]


class WriteSceneTests(Base):
    def test_request_shape_and_parsed_result(self):
        os.environ["ANTHROPIC_API_KEY"] = "must-not-be-sent"
        out = sb.write_scene("ឪពុកនិងកូនជួបគ្នា", era="KhmerRouge", tone="Dark")
        self.assertTrue(out["ok"], out["error"])
        self.assertIn("ពុក", out["scene"])
        self.assertEqual(out["box1"], "Khmer folk ballad, tro sau, slow 68 BPM, grief")
        self.assertIn("[Verse]", out["box2"])
        self.assertIn("គ្មានទូរស័ព្ទ", out["notes"])
        self.assertEqual(out["warnings"], [])
        self.assertEqual(out["usage"]["cache_read_input_tokens"], 800)

        path, headers, body = REQUESTS[0]
        headers = {k.lower(): v for k, v in headers.items()}
        self.assertEqual(path, "/v1/messages")
        self.assertEqual(headers["authorization"], "Bearer ace-key")
        self.assertNotIn("x-api-key", headers)
        self.assertIn(sb.FALLBACK_BETA, headers["anthropic-beta"])
        self.assertEqual(body["model"], "claude-opus-5-5")
        self.assertEqual(body["fallbacks"], "default")
        self.assertTrue(body["stream"])
        self.assertEqual(body["max_tokens"], 64000)
        self.assertEqual(body["output_config"], {"effort": "high"})
        self.assertNotIn("thinking", body)
        self.assertEqual(body["system"][0]["cache_control"], {"type": "ephemeral", "ttl": "1h"})
        self.assertEqual(body["system"][0]["text"], sb.BUILTIN_SYSTEM)
        user = body["messages"][0]["content"]
        self.assertIn("[C: ERA = KhmerRouge]", user)
        self.assertIn("[C: TONE = Dark]", user)
        self.assertIn("<request>\nឪពុកនិងកូនជួបគ្នា\n</request>", user)

    def test_system_prompt_is_stable_between_calls(self):
        sb.write_scene("a", era="Angkor")
        sb.write_scene("b", era="Funan", tone="Epic")
        self.assertEqual(REQUESTS[0][2]["system"], REQUESTS[1][2]["system"])

    def test_private_kernel_and_era_dna_are_loaded_from_server_paths(self):
        with tempfile.TemporaryDirectory() as d:
            kernel = os.path.join(d, "kernel.md")
            with open(kernel, "w", encoding="utf-8") as f:
                f.write("PRIVATE VO5 KERNEL v9.2")
            os.makedirs(os.path.join(d, "eras"))
            with open(os.path.join(d, "eras", "khmer-rouge.json"), "w", encoding="utf-8") as f:
                json.dump({"technology_tools": ["no phones"]}, f)
            os.environ["VO5_KERNEL_PATH"] = kernel
            os.environ["VO5_ERA_DNA_DIR"] = os.path.join(d, "eras")
            sb.write_scene("x", era="Khmer Rouge")
        body = REQUESTS[0][2]
        self.assertEqual(body["system"][0]["text"], "PRIVATE VO5 KERNEL v9.2")
        self.assertIn('<era_dna era="Khmer Rouge">\n{"technology_tools":["no phones"]}', body["messages"][0]["content"])

    def test_fallbacks_can_be_turned_off(self):
        os.environ["VO5_CLAUDE_FALLBACKS"] = "off"
        sb.write_scene("x")
        path, headers, body = REQUESTS[0]
        self.assertNotIn("fallbacks", body)
        self.assertNotIn(sb.FALLBACK_BETA, {k.lower(): v for k, v in headers.items()}.get("anthropic-beta", ""))

    def test_refusal_is_an_error_with_category(self):
        Fake.stop_reason = "refusal"
        Fake.stop_details = {"type": "refusal", "category": "cyber", "explanation": "x"}
        out = sb.write_scene("x")
        self.assertFalse(out["ok"])
        self.assertIn("បដិសេធ", out["error"])
        self.assertIn("cyber", out["error"])

    def test_cut_off_and_long_box1_and_fallback_model_warn(self):
        Fake.stop_reason = "max_tokens"
        Fake.model = "claude-opus-4-8"
        Fake.text = GOOD.replace("Khmer folk ballad, tro sau, slow 68 BPM, grief", "x" * 130)
        out = sb.write_scene("x")
        self.assertTrue(out["ok"])
        joined = " ".join(out["warnings"])
        self.assertIn("max_tokens", joined)
        self.assertIn("130", joined)
        self.assertIn("claude-opus-4-8", joined)
        self.assertEqual(len(out["box1"]), 130)   # never cut silently

    def test_unexpected_format_keeps_raw_text(self):
        Fake.text = "just prose"
        out = sb.write_scene("x")
        self.assertFalse(out["ok"])
        self.assertEqual(out["raw"], "just prose")

    def test_key_without_claude_access_is_reported(self):
        Fake.status = 403
        out = sb.write_scene("x")
        self.assertFalse(out["ok"])
        self.assertIn("403", out["error"])
        self.assertIn("restricted", out["error"])


class ValidationTests(Base):
    def test_checks_before_any_request(self):
        self.assertIn("សំណើ", sb.write_scene("  ")["error"])
        self.assertIn("Atlantis", sb.write_scene("x", era="Atlantis")["error"])
        self.assertIn("effort", sb.write_scene("x", effort="huge")["error"])
        self.assertEqual(REQUESTS, [])

    def test_missing_key(self):
        del os.environ["VO5_CLAUDE_API_KEY"]
        self.assertIn("ACEDATACLOUD_API_KEY", sb.write_scene("x")["error"])
        os.environ["SUNO_API_KEY"] = "suno-key"
        sb.write_scene("x")
        self.assertEqual({k.lower(): v for k, v in REQUESTS[0][1].items()}["authorization"], "Bearer suno-key")

    def test_effort_from_env_and_future_era_has_no_dna(self):
        os.environ["VO5_CLAUDE_EFFORT"] = "xhigh"
        os.environ["VO5_ERA_DNA_DIR"] = "/nonexistent"
        sb.write_scene("x", era="Future")
        body = REQUESTS[0][2]
        self.assertEqual(body["output_config"], {"effort": "xhigh"})
        self.assertNotIn("<era_dna", body["messages"][0]["content"])


if __name__ == "__main__":
    unittest.main()
