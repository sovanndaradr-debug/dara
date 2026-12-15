"""
VO5 Studio: video (Veo 3.1) and image (Nano Banana 2.1) through one of two providers.

Decision (owner, 2026-12-15): text (Claude) and music (Suno) stay on AceData Cloud.
Video and images may also go through APIPass, which is cheaper for them. Pick one with
VO5_MEDIA_PROVIDER = "acedata" (default) or "apipass". Everything else in the app keeps
calling the same three functions, whichever provider is chosen:

    client = MediaClient()
    job = client.create_video("...", aspect_ratio="16:9")      # {"ok", "task_id", "error"}
    job = client.create_image("...", aspect_ratio="1:1")
    res = client.retrieve("video", job["task_id"])            # {"state", "urls", "error"}

state is "pending", "succeeded" or "failed". A create is never re-sent automatically:
each one is billed, so an unfinished task is looked up again by its task_id.

AceData Cloud (https://platform.acedata.cloud/documents/veo-videos, .../nano-banana-images)
  POST /veo/videos          {"action":"text2video"|"image2video","model","prompt","aspect_ratio",
                             "resolution","image_urls","async":true} -> {"task_id"}
  POST /nano-banana/images  {"action":"generate"|"edit","model","prompt","image_urls",
                             "aspect_ratio","resolution","async":true} -> {"task_id"}
  POST /veo/tasks, /nano-banana/tasks  {"action":"retrieve","id"}
  Since late 2026 every legacy Veo model ID renders with Veo 3.1 Lite but is billed at its
  own price, so the default is veo31-lite (0.90 Credits).
APIPass (https://apipass.dev/document/apipass-sdk-guide)
  POST /api/v1/jobs/createTask {"model","channel","input":{...},"callBackUrl"} -> data.taskId
  GET  /api/v1/jobs/recordInfo?taskId=... -> data.state "success"|"fail", data.resultJson
  The cheap prices on its site are for channel "starter", which it calls less stable;
  APIPASS_CHANNEL defaults to "auto".

Keys stay on the server and are read at call time:
  ACEDATACLOUD_API_KEY (falls back to SUNO_API_KEY), APIPASS_API_KEY.
Optional: VO5_VIDEO_MODEL, VO5_IMAGE_MODEL, VO5_ACEDATA_BASE_URL, VO5_APIPASS_BASE_URL (host only,
without /api/v1; the SDK's own APIPASS_BASE_URL is not read because it includes /api/v1).
Only the standard library is used, so this module can run without Gradio.
"""

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

# APIPass sits behind Cloudflare, which refuses the default "Python-urllib" agent
# with a 403 (error 1010) before the request reaches the API.
USER_AGENT = "vo5-studio/1.0"

ACEDATA, APIPASS = "acedata", "apipass"
PROVIDERS = (ACEDATA, APIPASS)
VIDEO, IMAGE = "video", "image"
PENDING, SUCCEEDED, FAILED = "pending", "succeeded", "failed"

DEFAULTS = {
    ACEDATA: {"base_url": "https://api.acedata.cloud", "video_model": "veo31-lite",
              "image_model": "nano-banana-2.1"},
    APIPASS: {"base_url": "https://api.apipass.dev", "video_model": "google/veo-3-1-fast",
              "image_model": "google/nano-banana-2-1"},
}
# What each provider accepts (from its docs, 2026-12-15).
VIDEO_RATIOS = {"16:9": "LANDSCAPE", "9:16": "PORTRAIT"}
IMAGE_RATIOS = {ACEDATA: ("1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9", "auto"),
                APIPASS: ("1:1", "16:9", "match_input_image")}
# APIPass's live schema for google/veo-3-1-fast (get_model) takes only prompt, aspect_ratio,
# video_generate_type and images; its web docs also list resolution and duration. Only the
# schema's fields are sent, so the APIPass video is 720p. Note: on 2026-12-15 every live
# text_to_video task (with or without those fields, channel auto) failed with
# 505 UNSUPPORTED_INPUT_80DB, while images worked; the cause is still unknown.
VIDEO_RESOLUTIONS = {ACEDATA: ("720p", "1080p"), APIPASS: ("720p",)}
IMAGE_RESOLUTIONS = ("1K", "2K", "4K")
APIPASS_CHANNELS = ("auto", "starter", "regular", "enterprise", "official")


def media_provider() -> str:
    return os.getenv("VO5_MEDIA_PROVIDER", ACEDATA).strip().lower() or ACEDATA


def _key_for(provider: str) -> str:
    if provider == APIPASS:
        return os.getenv("APIPASS_API_KEY", "").strip()
    return (os.getenv("ACEDATACLOUD_API_KEY", "") or os.getenv("SUNO_API_KEY", "")).strip()


def _key_name(provider: str) -> str:
    return "APIPASS_API_KEY" if provider == APIPASS else "ACEDATACLOUD_API_KEY"


def _fail(message: str) -> Dict[str, Any]:
    return {"ok": False, "task_id": "", "error": message}


class MediaClient:
    """Every method returns data; none raises."""

    def __init__(self, provider: Optional[str] = None, api_key: Optional[str] = None,
                 base_url: Optional[str] = None, channel: Optional[str] = None, timeout: int = 60):
        self.provider = (provider or media_provider()).lower()
        self.base_url = (base_url or os.getenv(f"VO5_{self.provider.upper()}_BASE_URL", "")
                         or DEFAULTS.get(self.provider, {}).get("base_url", "")).rstrip("/")
        self._api_key = api_key
        self.channel = (channel or os.getenv("APIPASS_CHANNEL", "auto")).strip().lower()
        self.timeout = timeout

    # ---------- plumbing ----------
    @property
    def api_key(self) -> str:
        return (self._api_key if self._api_key is not None else _key_for(self.provider)).strip()

    def _check(self) -> Optional[str]:
        if self.provider not in PROVIDERS:
            return f"VO5_MEDIA_PROVIDER '{self.provider}' មិនស្គាល់ (ប្រើ {' ឬ '.join(PROVIDERS)})"
        if not self.api_key:
            return f"មិនទាន់កំណត់ {_key_name(self.provider)} នៅលើ server"
        if self.provider == APIPASS and self.channel not in APIPASS_CHANNELS:
            return f"APIPASS_CHANNEL '{self.channel}' មិនស្គាល់"
        return None

    def _request(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        headers = {"authorization": f"Bearer {self.api_key}", "accept": "application/json",
                   "user-agent": USER_AGENT}
        data = None
        if payload is not None:
            headers["content-type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
                return body if isinstance(body, dict) else {}   # AceData answers a bare null for an unknown task
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", errors="ignore")
            try:
                body = json.loads(text)
                body = body if isinstance(body, dict) else {}
            except ValueError:
                body = {"error": {"message": text[:300]}}
            body.setdefault("error", {"message": body.get("msg") or body.get("message") or f"HTTP {e.code}"})
            body["status_code"] = e.code
            return body
        except Exception as e:  # network, timeout, bad JSON
            return {"error": {"message": str(e)[:300], "code": "network"}}

    @staticmethod
    def _error_text(resp: Dict[str, Any], fallback: str) -> str:
        err = resp.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or fallback)[:300]
        if err:
            return str(err)[:300]
        return str(resp.get("msg") or resp.get("message") or fallback)[:300]

    def _created(self, resp: Dict[str, Any]) -> Dict[str, Any]:
        if self.provider == APIPASS:
            data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
            task_id = data.get("taskId") or ""
            ok = bool(task_id) and resp.get("code", 200) == 200
        else:
            task_id = resp.get("task_id") or ""
            ok = bool(task_id) and resp.get("success", True) is not False
        if ok:
            return {"ok": True, "task_id": str(task_id), "error": ""}
        return _fail(self._error_text(resp, "មិនបានទទួល task_id"))

    # ---------- create ----------
    def create_video(self, prompt: str, aspect_ratio: str = "16:9", image_urls: Optional[List[str]] = None,
                     resolution: str = "720p", duration: Optional[int] = None, model: Optional[str] = None,
                     callback_url: str = "") -> Dict[str, Any]:
        problem = self._check()
        if problem:
            return _fail(problem)
        prompt = (prompt or "").strip()
        images = [u for u in (image_urls or []) if u]
        if not prompt:
            return _fail("សូមសរសេរ prompt សម្រាប់វីដេអូ")
        if aspect_ratio not in VIDEO_RATIOS:
            return _fail(f"វីដេអូគាំទ្រតែ {', '.join(VIDEO_RATIOS)} (បានស្នើ {aspect_ratio})")
        if resolution not in VIDEO_RESOLUTIONS[self.provider]:
            return _fail(f"{self.provider} មិនគាំទ្រ resolution {resolution}")
        if len(images) > 2:
            return _fail("ដាក់រូបភាពបានតែ ១ (ស៊ុមដំបូង) ឬ ២ (ស៊ុមដំបូង និងចុងក្រោយ)")
        if duration and self.provider == APIPASS:
            return _fail("APIPass Veo Fast មិនទទួលការកំណត់រយៈពេលវីដេអូទេ (ដក duration ចេញ)")
        model = model or os.getenv("VO5_VIDEO_MODEL") or DEFAULTS[self.provider]["video_model"]

        if self.provider == APIPASS:
            inp: Dict[str, Any] = {"prompt": prompt, "aspect_ratio": VIDEO_RATIOS[aspect_ratio],
                                   "video_generate_type": "frames_to_video" if images else "text_to_video"}
            if images:
                inp["images"] = images
            payload: Dict[str, Any] = {"model": model, "channel": self.channel, "input": inp}
            if callback_url:
                payload["callBackUrl"] = callback_url
            return self._created(self._request("POST", "/api/v1/jobs/createTask", payload))

        payload = {"action": "image2video" if images else "text2video", "model": model, "prompt": prompt,
                   "aspect_ratio": aspect_ratio, "resolution": resolution, "async": True}
        if images:
            payload["image_urls"] = images
        if callback_url:
            payload["callback_url"] = callback_url
        return self._created(self._request("POST", "/veo/videos", payload))

    def create_image(self, prompt: str, aspect_ratio: str = "16:9", image_urls: Optional[List[str]] = None,
                     resolution: str = "1K", model: Optional[str] = None,
                     callback_url: str = "") -> Dict[str, Any]:
        problem = self._check()
        if problem:
            return _fail(problem)
        prompt = (prompt or "").strip()
        images = [u for u in (image_urls or []) if u]
        if not prompt:
            return _fail("សូមសរសេរ prompt សម្រាប់រូបភាព")
        if aspect_ratio not in IMAGE_RATIOS[self.provider]:
            return _fail(f"{self.provider} គាំទ្រតែ {', '.join(IMAGE_RATIOS[self.provider])} (បានស្នើ {aspect_ratio})")
        if resolution not in IMAGE_RESOLUTIONS:
            return _fail(f"resolution ត្រូវតែ {', '.join(IMAGE_RESOLUTIONS)}")
        model = model or os.getenv("VO5_IMAGE_MODEL") or DEFAULTS[self.provider]["image_model"]

        if self.provider == APIPASS:
            inp = {"prompt": prompt, "aspect_ratio": aspect_ratio, "resolution": resolution, "output_format": "jpg"}
            if images:
                inp["image_input"] = images
            payload = {"model": model, "channel": self.channel, "input": inp}
            if callback_url:
                payload["callBackUrl"] = callback_url
            return self._created(self._request("POST", "/api/v1/jobs/createTask", payload))

        payload = {"action": "edit" if images else "generate", "model": model, "prompt": prompt,
                   "aspect_ratio": aspect_ratio, "resolution": resolution, "async": True}
        if images:
            payload["image_urls"] = images
        if callback_url:
            payload["callback_url"] = callback_url
        return self._created(self._request("POST", "/nano-banana/images", payload))

    # ---------- retrieve ----------
    def retrieve(self, kind: str, task_id: str) -> Dict[str, Any]:
        problem = self._check()
        if problem:
            return {"state": FAILED, "urls": [], "error": problem}
        if kind not in (VIDEO, IMAGE) or not task_id:
            return {"state": FAILED, "urls": [], "error": "kind ឬ task_id មិនត្រឹមត្រូវ"}
        if self.provider == APIPASS:
            resp = self._request("GET", "/api/v1/jobs/recordInfo?" + urllib.parse.urlencode({"taskId": task_id}))
            return parse_apipass_record(resp)
        path = "/veo/tasks" if kind == VIDEO else "/nano-banana/tasks"
        return parse_acedata_task(self._request("POST", path, {"action": "retrieve", "id": task_id}), kind)


# ---------- response parsing (module level so tests and callbacks can use them) ----------
def _urls_from_items(items: Any, keys: tuple) -> List[str]:
    urls: List[str] = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, str) and item.startswith("http"):
            urls.append(item)
        elif isinstance(item, dict):
            for k in keys:
                if isinstance(item.get(k), str) and item[k]:
                    urls.append(item[k])
                    break
    return urls


def parse_acedata_task(resp: Dict[str, Any], kind: str) -> Dict[str, Any]:
    """AceData task: {"id", "response": {"success", "data": [{"state", "video_url"|"image_url"}]}}."""
    if resp.get("error") and not resp.get("response"):
        network = isinstance(resp["error"], dict) and resp["error"].get("code") == "network"
        return {"state": PENDING if network else FAILED, "urls": [], "error": MediaClient._error_text(resp, "error")}
    body = resp.get("response") if isinstance(resp.get("response"), dict) else resp
    if not body:
        return {"state": PENDING, "urls": [], "error": ""}   # task not visible yet
    if body.get("success") is False:
        return {"state": FAILED, "urls": [], "error": MediaClient._error_text(body, "ការបង្កើតបរាជ័យ")}
    items = body.get("data") or []
    keys = ("video_url", "url") if kind == VIDEO else ("image_url", "url")
    urls = _urls_from_items(items, keys)
    states = {str(i.get("state", "")).lower() for i in items if isinstance(i, dict)}
    if states & {"failed", "fail", "error"} and not urls:
        return {"state": FAILED, "urls": [], "error": "ការបង្កើតបរាជ័យ"}
    if urls and not (states - {"succeeded", "success", "complete", "completed", ""}):
        return {"state": SUCCEEDED, "urls": urls, "error": ""}
    return {"state": PENDING, "urls": [], "error": ""}


def parse_apipass_record(resp: Dict[str, Any]) -> Dict[str, Any]:
    """APIPass recordInfo or callback: {"code", "data": {"state", "resultJson", "failCode", "failMsg"}}.
    A task counts as done only when code is 200, state is "success" and there is at least one URL."""
    data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
    if not data:
        if resp.get("error"):
            network = isinstance(resp["error"], dict) and resp["error"].get("code") == "network"
            return {"state": PENDING if network else FAILED, "urls": [],
                    "error": MediaClient._error_text(resp, "error")}
        return {"state": PENDING, "urls": [], "error": ""}
    state = str(data.get("state", "")).lower()
    if state == "fail":
        msg = " ".join(str(x) for x in (data.get("failCode"), data.get("failMsg")) if x) or "ការបង្កើតបរាជ័យ"
        return {"state": FAILED, "urls": [], "error": msg[:300]}
    if state != "success" or resp.get("code", 200) != 200:
        return {"state": PENDING, "urls": [], "error": ""}
    result = data.get("resultJson") or data.get("result") or {}
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            result = {}
    urls = [u for u in (result.get("resultUrls") or []) if isinstance(u, str) and u] if isinstance(result, dict) else []
    if not urls and isinstance(result, dict):
        urls = _urls_from_items(result.get("data"), ("video_url", "image_url", "audio_url", "url"))
    if not urls:
        return {"state": FAILED, "urls": [], "error": "ភារកិច្ចបញ្ចប់ ប៉ុន្តែគ្មាន URL លទ្ធផល"}
    return {"state": SUCCEEDED, "urls": urls, "error": ""}
