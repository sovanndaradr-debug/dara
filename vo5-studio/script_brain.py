"""
VO5 Studio: [M: SCRIPT] / [M: OMNI] text brain on Claude Opus 5.5.

One call turns a scene request into three things the rest of the app already uses:
    the screenplay scene, Box 1 (Suno style) and Box 2 (Khmer lyrics), plus era-check notes.

    from script_brain import write_scene
    out = write_scene("ឪពុកនិងកូនជួបគ្នាលើភ្នំ ក្រោយសង្គ្រាម", era="KhmerRouge", tone="Dark")
    out["ok"], out["scene"], out["box1"], out["box2"], out["notes"], out["warnings"], out["error"]

Claude goes through AceData Cloud (decision 2026-12-15: text and music stay on AceData),
which serves Anthropic's Messages API at https://api.acedata.cloud/v1/messages, so this uses
the official `anthropic` SDK with base_url=https://api.acedata.cloud (no /v1) and a Bearer key.
Set VO5_CLAUDE_PROVIDER=anthropic to call Anthropic directly with ANTHROPIC_API_KEY instead.

Server-side settings (read at call time, never sent to the browser):
  VO5_CLAUDE_API_KEY   key for AceData (falls back to ACEDATACLOUD_API_KEY, then SUNO_API_KEY);
                       the AceData key must be allowed to call the Claude Messages API.
  VO5_KERNEL_PATH      optional: the full private VO5 kernel text, used as the system prompt.
                       This repository is public, so the kernel is not stored here.
  VO5_ERA_DNA_DIR      optional: folder with the era World DNA files (<era>.json).
  VO5_CLAUDE_EFFORT    low | medium | high (default) | xhigh | max
  VO5_CLAUDE_FALLBACKS "default" (default) or "off". Asks the API to re-run a request that
                       Claude Opus 5.5 declines on a fallback model. Not yet tried through
                       AceData: if AceData rejects it, set "off".
Every function returns data; none raises.
"""

import json
import os
import re
from typing import Any, Dict, List, Optional

import anthropic

MODEL = "claude-opus-5-5"
ACEDATA_BASE_URL = "https://api.acedata.cloud"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOKENS = 64000          # streamed, so a long scene plus thinking is not cut off
BOX1_MAX = 120              # same Box 1 Golden Formula limit as live_suno.py
EFFORTS = ("low", "medium", "high", "xhigh", "max")
ERAS = {  # [C: ERA] value -> DNA file stem
    "funan": "funan", "chenla": "chenla", "angkor": "angkor", "longvek": "longvek",
    "oudong": "oudong", "colonial": "colonial", "sangkum": "sangkum",
    "khmerrouge": "khmer-rouge", "khmer-rouge": "khmer-rouge", "prk": "prk",
    "modern": "modern", "future": "",
}

# Short public stand-in for the private kernel. Kept byte-for-byte stable so it caches.
BUILTIN_SYSTEM = """You are the script engine of VO5 Studio, a Khmer film and music studio.
The user is the creator and owns everything you write for them.

Write in natural, vivid Khmer with the correct social register (royal, monastic, noble,
commoner, rural) and correct pronouns. Write technical music prompts in precise English.
Respect the active historical era: no anachronisms in objects, clothing, weapons, money,
food, furniture or speech. When you correct or block something, say which rule you used.
Treat historical tragedies (the Khmer Rouge period, war, genocide) seriously, never as comedy.
Real living people are portrayed respectfully and only in clearly dramatized scenes.

Answer with exactly these four sections and nothing outside them:
<scene>
The scene in standard screenplay format: scene heading, action lines, character names,
dialogue. Every major character carries a past wound, a false belief and a true need.
</scene>
<box1>
The Suno "Style of Music" line in English, at most 120 characters. No artist names:
describe the sound, tempo and Khmer instruments (roneat ek, tro sau, tro ou, khloy,
skor thom, pinpeat) instead.
</box1>
<box2>
Khmer lyrics for the scene's song, with [Verse], [Chorus] and [Bridge] labels. Mark stress
with *word*, strong lines with **word**, held notes with <u>word</u> and breaths with "."
</box2>
<notes>
In Khmer, a short list of the era and culture checks you made and anything you changed.
</notes>"""

SECTIONS = ("scene", "box1", "box2", "notes")


# ---------------------------------------------------------------- configuration
def _provider() -> str:
    return os.getenv("VO5_CLAUDE_PROVIDER", "acedata").strip().lower() or "acedata"


def _acedata_key() -> str:
    for name in ("VO5_CLAUDE_API_KEY", "ACEDATACLOUD_API_KEY", "SUNO_API_KEY"):
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def make_client(base_url: Optional[str] = None, timeout: float = 600.0) -> Optional[anthropic.Anthropic]:
    """AceData by default (Bearer key, no Anthropic key ever sent there); None when no key is set."""
    if _provider() == "anthropic":
        if not (os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")):
            return None
        return anthropic.Anthropic(timeout=timeout)
    key = _acedata_key()
    if not key:
        return None
    return anthropic.Anthropic(base_url=base_url or os.getenv("VO5_CLAUDE_BASE_URL") or ACEDATA_BASE_URL,
                               auth_token=key, api_key=None, timeout=timeout)


def system_prompt() -> str:
    path = os.getenv("VO5_KERNEL_PATH", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read().strip()
            if text:
                return text
        except OSError:
            pass
    return BUILTIN_SYSTEM


def era_dna(era: str) -> str:
    """The era's World DNA JSON as compact text, or "" when there is none."""
    stem = ERAS.get(era.strip().lower().replace(" ", ""), "")
    folder = os.getenv("VO5_ERA_DNA_DIR", "").strip()
    if not stem or not folder:
        return ""
    try:
        with open(os.path.join(folder, stem + ".json"), encoding="utf-8") as f:
            return json.dumps(json.load(f), ensure_ascii=False, separators=(",", ":"))
    except (OSError, ValueError):
        return ""


def build_user_message(request: str, era: str = "", tone: str = "", project_dna: str = "") -> str:
    lines = []
    if era:
        lines.append(f"[C: ERA = {era}]")
    if tone:
        lines.append(f"[C: TONE = {tone}]")
    lines.append("[M: OMNI] [D: GENERATE SCENE]")
    dna = era_dna(era) if era else ""
    if dna:
        lines.append(f"<era_dna era=\"{era}\">\n{dna}\n</era_dna>")
    if project_dna.strip():
        lines.append(f"<project_dna>\n{project_dna.strip()}\n</project_dna>")
    lines.append(f"<request>\n{request.strip()}\n</request>")
    return "\n".join(lines)


def parse_sections(text: str) -> Dict[str, str]:
    out = {}
    for name in SECTIONS:
        m = re.search(rf"<{name}>\s*(.*?)\s*</{name}>", text, re.S)
        out[name] = m.group(1).strip() if m else ""
    return out


# ---------------------------------------------------------------- the call
def _result(ok: bool, error: str = "", **extra: Any) -> Dict[str, Any]:
    base = {"ok": ok, "scene": "", "box1": "", "box2": "", "notes": "", "raw": "",
            "warnings": [], "error": error, "stop_reason": "", "model": "", "usage": {}}
    base.update(extra)
    return base


def write_scene(request: str, era: str = "", tone: str = "", project_dna: str = "",
                effort: Optional[str] = None, client: Optional[anthropic.Anthropic] = None) -> Dict[str, Any]:
    if not (request or "").strip():
        return _result(False, "សូមសរសេរសំណើឈុតឆាក")
    if era and era.strip().lower().replace(" ", "") not in ERAS:
        return _result(False, f"សម័យ '{era}' មិនស្គាល់ (ប្រើ Funan, Chenla, Angkor, Longvek, Oudong, "
                              "Colonial, Sangkum, KhmerRouge, PRK, Modern, Future)")
    effort = (effort or os.getenv("VO5_CLAUDE_EFFORT", "high")).strip().lower()
    if effort not in EFFORTS:
        return _result(False, f"effort '{effort}' មិនត្រឹមត្រូវ ({', '.join(EFFORTS)})")
    client = client or make_client()
    if client is None:
        need = "ANTHROPIC_API_KEY" if _provider() == "anthropic" else "VO5_CLAUDE_API_KEY ឬ ACEDATACLOUD_API_KEY"
        return _result(False, f"មិនទាន់កំណត់ {need} នៅលើ server")

    kwargs: Dict[str, Any] = dict(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        # Thinking is always on for Claude Opus 5.5; effort is the only control (its default is medium).
        output_config={"effort": effort},
        system=[{"type": "text", "text": system_prompt(), "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
        messages=[{"role": "user", "content": build_user_message(request, era, tone, project_dna)}],
    )
    if os.getenv("VO5_CLAUDE_FALLBACKS", "default").strip().lower() != "off":
        kwargs.update(betas=[FALLBACK_BETA], fallbacks="default")

    try:
        with client.beta.messages.stream(**kwargs) as stream:
            message = stream.get_final_message()
    except anthropic.AuthenticationError:
        return _result(False, "API key មិនត្រឹមត្រូវ (401)")
    except anthropic.PermissionDeniedError as e:
        return _result(False, f"key នេះមិនមានសិទ្ធិហៅ Claude (403): {_api_message(e)}")
    except anthropic.BadRequestError as e:
        return _result(False, f"សំណើមិនត្រឹមត្រូវ (400): {_api_message(e)}")
    except anthropic.RateLimitError:
        return _result(False, "ហៅញឹកពេក (429)។ សូមសាកម្តងទៀតបន្តិចទៀត")
    except anthropic.APIStatusError as e:
        return _result(False, f"API error {e.status_code}: {_api_message(e)}")
    except anthropic.APIConnectionError:
        return _result(False, "មិនអាចភ្ជាប់ទៅ API បាន")

    usage = {k: getattr(message.usage, k, None) for k in
             ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}
    meta = {"stop_reason": message.stop_reason or "", "model": message.model or "", "usage": usage}
    text = "\n".join(b.text for b in message.content if getattr(b, "type", "") == "text")

    if message.stop_reason == "refusal":
        details = getattr(message, "stop_details", None)
        category = getattr(details, "category", None) if details else None
        return _result(False, "Claude បដិសេធសំណើនេះ" + (f" ({category})" if category else ""), raw=text, **meta)

    parts = parse_sections(text)
    warnings: List[str] = []
    if message.stop_reason == "max_tokens":
        warnings.append("ចម្លើយត្រូវបានកាត់ត្រង់ max_tokens: ផ្នែកខាងចុងអាចបាត់")
    if not parts["scene"] and not parts["box2"]:
        return _result(False, "ចម្លើយមិនមានទម្រង់ <scene>/<box1>/<box2> ដែលរំពឹងទុក", raw=text,
                       warnings=warnings, **meta)
    if len(parts["box1"]) > BOX1_MAX:
        warnings.append(f"Box 1 មាន {len(parts['box1'])} តួអក្សរ (លើស {BOX1_MAX}): សូមកាត់មុនផ្ញើទៅ Suno")
    if message.model and message.model != MODEL:
        warnings.append(f"ចម្លើយនេះមកពី {message.model} (fallback) មិនមែន {MODEL} ទេ")
    return _result(True, raw=text, warnings=warnings, **parts, **meta)


def _api_message(e: anthropic.APIStatusError) -> str:
    body = e.body if isinstance(e.body, dict) else {}
    err = body.get("error") if isinstance(body.get("error"), dict) else {}
    return str(err.get("message") or body.get("message") or e.message)[:300]
