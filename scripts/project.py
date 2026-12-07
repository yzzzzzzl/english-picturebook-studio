"""Project state, content fingerprints, dependency invalidation and approvals.

This module is the execution ledger of the picturebook studio. Every asset is
validated by content digest + input fingerprint; file existence alone never
counts as valid. Ported to Python from the original Node reference, rewritten
from scratch with identical semantics.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
SKILL_BIN = SKILL_DIR / "bin"

VOICE_PRESETS: dict[str, dict[str, Any]] = {
    "storyteller-warm": {
        "name": "en-US-JennyNeural", "rate": 135,
        "speakers": {"narrator": "en-US-JennyNeural", "child": "en-US-AnaNeural", "adult": "en-US-GuyNeural"},
    },
    "kid-cute": {
        "name": "en-US-AnaNeural", "rate": 135,
        "speakers": {"narrator": "en-US-AnaNeural", "child": "en-US-AnaNeural", "adult": "en-US-JennyNeural"},
    },
    "british-gentle": {
        "name": "en-GB-SoniaNeural", "rate": 135,
        "speakers": {"narrator": "en-GB-SoniaNeural", "child": "en-GB-MaisieNeural", "adult": "en-GB-RyanNeural"},
    },
    "bilingual-dialogue": {
        "name": "en-US-JennyNeural", "rate": 135,
        "speakers": {"narrator": "en-US-JennyNeural", "child": "en-US-AnaNeural",
                     "bunny": "en-US-AnaNeural", "mama": "en-US-AriaNeural", "adult": "en-US-GuyNeural"},
    },
}

DEFAULTS: dict[str, Any] = {
    "profile": "vertical-short", "route": "manual-seedance", "reviewMode": "fast",
    "layout": "fullscreen", "audienceAge": "4-8", "englishLevel": "pre-A1 to A1",
    "sceneCount": 5, "artRatio": "9:16", "outputRatio": "9:16",
    "pauseSeconds": 0.6, "minSceneSeconds": 3, "transitionSeconds": 0.3, "endingCard": True,
    "voice": {"engine": "edge-tts", "preset": "kid-cute", "name": "", "rate": 135, "speakers": {}},
    "captions": {
        "font": "PingFang SC" if platform.system() == "Darwin" else "Arial Unicode MS",
        "fontDir": "", "englishSize": 86, "chineseSize": 64, "burnIn": True,
    },
    "image": {"model": "seedream-5-0-lite-260128", "size": "2K", "maxConcurrent": 2},
    "video": {
        "model": "dreamina-seedance-2-0-mini-260128",
        "pilotModel": "dreamina-seedance-2-0-fast-260128",
        "batchModel": "dreamina-seedance-2-0-mini-260128",
        "modelStrategy": "smart-budget", "targetSeconds": 4, "resolution": "720p",
        "maxConcurrent": 2, "generateAudio": False,
    },
}


def resolve_bin(name: str, env_key: str | None = None) -> str:
    """Resolve an executable from env override, bundled bin, or common paths."""
    if env_key and os.environ.get(env_key):
        return os.environ[env_key]
    ext = ".exe" if platform.system() == "Windows" else ""
    candidates = [
        SKILL_BIN / f"{name}{ext}",
        Path.home() / ".local" / "bin" / f"{name}{ext}",
        Path("/opt/homebrew/bin") / name,
        Path("/usr/local/bin") / name,
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return str(candidate)
    return name


def video_model_for_scene(project: dict, scene_id: str) -> str:
    v = project["config"].get("video") or {}
    if v.get("modelStrategy") == "smart-budget":
        scenes = project.get("story", {}).get("scenes") or []
        first_id = scenes[0]["id"] if scenes else None
        return (v.get("pilotModel") or v.get("model")) if scene_id == first_id else (v.get("batchModel") or v.get("model"))
    return v.get("model")


def hash_value(value: Any) -> str:
    """SHA-256 of a string or any JSON-serializable value."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest(file: Path | str) -> str | None:
    file = Path(file)
    if not file.exists():
        return None
    return hashlib.sha256(file.read_bytes()).hexdigest()


def read_json(file: Path | str, fallback: Any = None) -> Any:
    file = Path(file)
    return json.loads(file.read_text(encoding="utf-8")) if file.exists() else fallback


def write_json(file: Path | str, value: Any) -> None:
    file = Path(file)
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_name(f"{file.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, file)


def merge(base: Any, change: Any = None) -> Any:
    """Recursively merge dicts; arrays and scalars replace."""
    change = change or {}
    result = copy.deepcopy(base)
    for key, value in change.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


def config_for(root: Path) -> dict:
    brief = read_json(root / "brief.json", {}) or {}
    saved = read_json(root / "preferences.json", {}) or {}
    config = merge(merge(DEFAULTS, brief.get("settings") or {}), saved)
    if os.environ.get("ARK_IMAGE_MODEL"):
        config["image"]["model"] = os.environ["ARK_IMAGE_MODEL"]
    if os.environ.get("LAS_VIDEO_MODEL"):
        config["video"]["model"] = os.environ["LAS_VIDEO_MODEL"]
    return config


def open_project(directory: Path | str) -> dict:
    root = Path(directory).resolve()
    story = read_json(root / "storyboard.json")
    if story is None:
        raise RuntimeError("Missing storyboard.json. Initialize a project first.")
    state_file = root / "workflow-state.json"
    old = read_json(state_file, {}) or {}
    if old.get("schemaVersion") == 2:
        state = old
    else:
        state = {"schemaVersion": 2, "approvals": {}, "assets": {}, "requests": [], "grants": [], "outputs": {}}
    state.setdefault("approvals", {})
    state.setdefault("assets", {})
    state.setdefault("requests", [])
    state.setdefault("grants", [])
    state.setdefault("outputs", {})

    def save() -> None:
        write_json(state_file, state)

    return {"root": root, "story": story, "config": config_for(root), "state": state, "save": save}


def run(program: str, args: list, options: dict | None = None) -> str:
    """Run a subprocess and return stdout; raise with stderr on failure."""
    cmd = [program] + [str(a) for a in args]
    kwargs: dict[str, Any] = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace"}
    if options:
        kwargs.update(options)
    try:
        result = subprocess.run(cmd, **kwargs)
    except FileNotFoundError as exc:
        raise RuntimeError(f"{Path(program).name} failed: {exc}") from exc
    if result.returncode != 0:
        tail = (result.stderr or result.stdout or "")[-1800:]
        raise RuntimeError(f"{Path(program).name} failed: {tail}")
    return result.stdout or ""


def probe(file: Path | str) -> dict:
    """Probe a media file with ffprobe; return duration and streams."""
    raw = run(resolve_bin("ffprobe", "FFPROBE"), [
        "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
        "-of", "json", str(file),
    ])
    info = json.loads(raw)
    return {"duration": float((info.get("format") or {}).get("duration") or 0), "streams": info.get("streams") or []}


def current(project: dict, kind: str, asset_id: str = "main") -> dict | None:
    """Return the current valid asset record, or None if stale/missing/invalid."""
    item = project["state"]["assets"].get(f"{kind}:{asset_id}")
    if not item or item.get("fingerprint") != fingerprint(project, kind, asset_id):
        return None
    file = inside(project["root"], item["path"])
    if not file.exists() or digest(file) != item.get("digest"):
        return None
    if kind == "image" and not current(project, "anchor"):
        return None
    if kind == "clip" and not current(project, "image", asset_id):
        return None
    return item


def audio_duration(project: dict, scene: dict) -> float | None:
    record = current(project, "audio", scene["id"])
    return probe(Path(project["root"]) / record["path"])["duration"] if record else None


def scene_duration(project: dict, scene: dict) -> float:
    actual = audio_duration(project, scene)
    if actual is None:
        return float(scene.get("durationSeconds") or 5)
    return max(float(project["config"].get("minSceneSeconds", 3)), actual + float(project["config"].get("pauseSeconds", 0.6)))


def fingerprint(project: dict, kind: str, asset_id: str = "main") -> str:
    scene = next((s for s in (project.get("story", {}).get("scenes") or []) if s.get("id") == asset_id), None)
    c = project["config"]
    story = project["story"]
    if kind == "anchor":
        return hash_value([story.get("stylePrefix"), story.get("visualBible"), c.get("artRatio"), c.get("image")])
    if scene is None:
        raise RuntimeError(f"Unknown scene {asset_id}")
    if kind == "audio":
        return hash_value([scene.get("english"), scene.get("speaker"), scene.get("voice"), c.get("voice")])
    if kind == "image":
        anchor = current(project, "anchor")
        return hash_value([scene.get("imagePrompt"), story.get("stylePrefix"),
                           (story.get("visualBible") or {}).get("mustKeep") or [],
                           c.get("artRatio"), c.get("image"), anchor["digest"] if anchor else None])
    if kind == "clip":
        image = current(project, "image", asset_id)
        return hash_value([scene.get("motionPrompt"), c.get("artRatio"),
                           int(scene_duration(project, scene) + 0.9999),  # ceil
                           video_model_for_scene(project, asset_id), (c.get("video") or {}).get("resolution"),
                           image["digest"] if image else None])
    raise RuntimeError(f"Unknown asset kind {kind}")


def record_asset(project: dict, kind: str, asset_id: str, file: Path, metadata: dict | None = None) -> dict:
    rec = dict(metadata or {})
    rec.update({
        "path": str(Path(file).relative_to(project["root"])).replace("\\", "/"),
        "fingerprint": fingerprint(project, kind, asset_id),
        "digest": digest(file),
        "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    project["state"]["assets"][f"{kind}:{asset_id}"] = rec
    project["save"]()
    return rec


def inside(root: Path, relative: str) -> Path:
    resolved = (root / relative).resolve()
    if not str(resolved).startswith(str(root.resolve()) + os.sep):
        raise RuntimeError("Asset path must stay inside the project.")
    return resolved


def story_key(project: dict) -> str:
    return hash_value(project["story"])


def render_key(project: dict, mode: str) -> str:
    scenes = project.get("story", {}).get("scenes") or []
    per_scene = []
    for s in scenes:
        sid = s["id"]
        per_scene.append([
            (current(project, "image", sid) or {}).get("digest"),
            (current(project, "audio", sid) or {}).get("digest"),
            (current(project, "clip", sid) or {}).get("digest") if mode == "final" else None,
        ])
    music = digest(Path(project["root"]) / "assets/audio/music.wav")
    return hash_value([project["story"], project["config"], mode, per_scene, music])


def approved(project: dict, stage: str) -> bool:
    fast = project["config"].get("reviewMode") == "fast"
    approvals = project["state"]["approvals"]
    if stage == "story":
        return approvals.get("story") == story_key(project)
    if stage == "anchor":
        anchor = current(project, "anchor")
        return bool(anchor and (approvals.get("anchor") == anchor["digest"] or (fast and approved(project, "story"))))
    if stage == "preview":
        if fast and approved(project, "story") and approved(project, "anchor") and all(
            current(project, "image", s["id"]) and current(project, "audio", s["id"])
            for s in (project.get("story", {}).get("scenes") or [])
        ):
            return True
        out = project["state"]["outputs"].get("preview")
        if not out:
            return False
        path = Path(project["root"]) / out["path"]
        return bool(out.get("key") == render_key(project, "preview") and out.get("digest") == digest(path) and approvals.get("preview") == out.get("key"))
    if stage == "pilot":
        if fast and approved(project, "preview"):
            return True
        scenes = project.get("story", {}).get("scenes") or []
        first = scenes[0] if scenes else None
        clip = current(project, "clip", first["id"]) if first else None
        return bool(clip and approvals.get("pilot") == clip["digest"])
    return False


def validate(story: dict) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    scenes = story.get("scenes") if isinstance(story.get("scenes"), list) else []
    if story.get("schemaVersion") not in (1, 2):
        errors.append("schemaVersion must be 1 or 2")
    for field in ("title", "profile", "stylePrefix"):
        if not str(story.get(field) or "").strip():
            errors.append(f"{field} is required")
    if not str((story.get("visualBible") or {}).get("anchorDescription") or "").strip():
        errors.append("visualBible.anchorDescription is required")
    expected = int(story.get("sceneCount") or len(scenes))
    if not (1 <= expected <= 24) or expected != len(scenes):
        errors.append("Provide 1–24 scenes matching sceneCount")
    ids: set[str] = set()
    for s in scenes:
        sid = str(s.get("id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", sid) or sid in ids:
            errors.append(f"Invalid or duplicate scene id: {sid}")
        ids.add(sid)
        for key in ("title", "english", "chinese", "imagePrompt", "motionPrompt"):
            if not str(s.get(key) or "").strip():
                errors.append(f"{sid}: {key} is required")
        duration = float(s.get("durationSeconds") or 0)
        if not (2 <= duration <= 30):
            errors.append(f"{sid}: durationSeconds must be 2–30")
        words = len(re.findall(r"[A-Za-z]+(?:['’-][A-Za-z]+)*", s.get("english") or ""))
        if not (4 <= words <= 12):
            warnings.append(f"{sid}: {words} English words; default target is 4–12")
    return {
        "valid": len(errors) == 0, "title": story.get("title"), "sceneCount": len(scenes),
        "totalDurationSeconds": sum(float(s.get("durationSeconds") or 0) for s in scenes),
        "errors": errors, "warnings": warnings,
    }


def require_valid(project: dict) -> dict:
    report = validate(project["story"])
    if not report["valid"]:
        raise RuntimeError("\n".join(report["errors"]))
    return report


def status(project: dict) -> dict:
    scenes = project.get("story", {}).get("scenes") or []
    assets = {}
    for kind in ("image", "audio", "clip"):
        assets[kind] = []
        for s in scenes:
            key = f"{kind}:{s['id']}"
            state = "ready" if current(project, kind, s["id"]) else ("stale" if key in project["state"]["assets"] else "missing")
            assets[kind].append({"id": s["id"], "status": state})
    gates = {stage: approved(project, stage) for stage in ("story", "anchor", "preview", "pilot")}
    route = (read_json(Path(project["root"]) / "brief.json", {}) or {}).get("route")
    illustrated = route == "local-motion-book"
    delivery_mode = "motion-book" if illustrated else "final"
    delivered = project["state"]["outputs"].get(delivery_mode)
    complete = bool(delivered and delivered.get("key") == render_key(project, delivery_mode)
                    and delivered.get("digest") == digest(Path(project["root"]) / delivered["path"]))
    if complete:
        nxt = "Delivery is current"
    elif not validate(project["story"])["valid"]:
        nxt = "Write and validate the storyboard"
    elif not gates["story"]:
        nxt = "Review and approve the story"
    elif not current(project, "anchor"):
        nxt = "Generate or import the character anchor"
    elif not gates["anchor"]:
        nxt = "Review and approve the anchor"
    elif any(x["status"] != "ready" for x in assets["image"]):
        nxt = "Generate or import missing/stale scene images"
    elif any(x["status"] != "ready" for x in assets["audio"]):
        nxt = "Generate or import narration"
    elif not gates["preview"]:
        nxt = "Render, review and approve the preview"
    elif illustrated:
        nxt = "Render the illustrated motion-book"
    elif not gates["pilot"]:
        nxt = "Generate, review and approve the pilot clip"
    elif any(x["status"] != "ready" for x in assets["clip"]):
        nxt = "Resume remaining video tasks"
    else:
        nxt = "Render the final animation"
    outputs = {}
    for mode, out in project["state"]["outputs"].items():
        outputs[mode] = {**out, "current": out.get("key") == render_key(project, mode) and out.get("digest") == digest(Path(project["root"]) / out["path"])}
    return {
        "title": project["story"].get("title"), "approvals": gates, "assets": assets,
        "nextAction": nxt,
        "requests": [{k: r.get(k) for k in ("id", "kind", "scene", "status", "taskId")} for r in project["state"]["requests"]],
        "outputs": outputs,
    }


class WorkflowLock:
    """Single-process lock guarding project mutations."""

    def __init__(self, project: dict):
        self.file = Path(project["root"]) / ".workflow.lock"
        self.released = False
        try:
            self.file.write_text(f"{os.getpid()}\n", encoding="utf-8")
        except FileExistsError as exc:
            raise RuntimeError("Another workflow command holds .workflow.lock. If its process has ended, remove that lock before resuming.") from exc

    def release(self) -> None:
        if not self.released:
            self.file.unlink(missing_ok=True)
            self.released = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()

    def __del__(self):
        try:
            self.release()
        except Exception:
            pass


def new_id() -> str:
    return str(uuid.uuid4())
