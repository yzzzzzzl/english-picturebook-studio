"""Paid provider adapter with authorization ledger and recovery.

Rewritten from scratch in Python. Safety design preserved: authorize before POST,
journal before submission, cap request/second counts (not money), never silently
resend an uncertain POST, download to temp + probe before registering.
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from project import (
    hash_value, current, approved, fingerprint, record_asset, scene_duration,
    require_valid, probe, video_model_for_scene, new_id,
)


def load_env(root: Path) -> None:
    for file in (root / ".env", Path.cwd() / ".env"):
        if not file.exists():
            continue
        for raw in file.read_text(encoding="utf-8").splitlines():
            match = __import__("re").match(r"^\s*([A-Z][A-Z0-9_]*)\s*=\s*(.*?)\s*$", raw)
            if not match:
                continue
            key, value = match.group(1), match.group(2)
            if value[:1] == value[-1:] and value[:1] in ("\"", "'"):
                value = value[1:-1]
            if key not in os.environ:
                os.environ[key] = value


def base_url(key: str, fallback: str) -> str:
    value = os.environ.get(key) or fallback
    parsed = urllib.parse.urlparse(value)
    if parsed.username or parsed.password or (parsed.scheme != "https" and parsed.hostname not in ("127.0.0.1", "localhost")):
        raise RuntimeError(f"{key} must use HTTPS and contain no credentials.")
    return value.rstrip("/")


def scope(project: dict) -> str:
    c = project["config"]
    return hash_value([project["story"].get("title"), len(project["story"].get("scenes") or []),
                       c.get("image"), c.get("video"), c.get("artRatio")])


def authorize(project: dict, limits: dict) -> dict:
    require_valid(project)
    image_requests = int(limits.get("images") or 0)
    video_requests = int(limits.get("videos") or 0)
    video_seconds = int(limits.get("seconds") or 0)
    max_attempts = int(limits.get("attempts") or 2)
    values = (image_requests, video_requests, video_seconds, max_attempts)
    if any(v < 0 for v in values) or not (1 <= max_attempts <= 5) or (video_requests > 0 and video_seconds < 4):
        raise RuntimeError("Use nonnegative integer image/video/second limits and 1–5 attempts. Video authorization needs seconds too.")
    grant = {
        "id": new_id(), "scope": scope(project), "imageRequests": image_requests,
        "videoRequests": video_requests, "videoSeconds": video_seconds, "maxAttempts": max_attempts,
        "expiresAt": int(time.time() * 1000) + 24 * 3600 * 1000,
    }
    project["state"]["grants"].append(grant)
    project["save"]()
    return {**grant, "note": "Request/second cap, not a currency cost cap. Includes retries. Only record this after user authorization."}


def reserve(project: dict, kind: str, scene: str, fp: str, duration: float | None) -> dict:
    related = [r for r in project["state"]["requests"] if r.get("kind") == kind and r.get("scene") == scene and r.get("fingerprint") == fp]
    unresolved = [r for r in related if r.get("status") in ("submitting", "unknown", "queued", "running", "succeeded")]
    if unresolved:
        raise RuntimeError(f"{kind} {scene} has a known or uncertain request. Resume/download or reconcile it before another submission.")
    current_scope = scope(project)
    now = int(time.time() * 1000)
    grant = None
    for g in reversed(project["state"]["grants"]):
        if g.get("scope") != current_scope or g.get("expiresAt", 0) < now or len(related) >= g.get("maxAttempts", 0):
            continue
        used = [r for r in project["state"]["requests"] if r.get("grant") == g["id"]]
        if kind == "video":
            vids = [r for r in used if r.get("kind") == "video"]
            total_seconds = sum(float(r.get("duration") or 0) for r in vids)
            if len(vids) < g.get("videoRequests", 0) and total_seconds + (duration or 0) <= g.get("videoSeconds", 0):
                grant = g
                break
        else:
            imgs = [r for r in used if r.get("kind") != "video"]
            if len(imgs) < g.get("imageRequests", 0):
                grant = g
                break
    if not grant:
        raise RuntimeError("No current authorization covers this request, retry count or video duration. Review the plan and authorize a bounded batch.")
    record = {"id": new_id(), "grant": grant["id"], "kind": kind, "scene": scene,
              "fingerprint": fp, "duration": duration, "status": "submitting",
              "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    project["state"]["requests"].append(record)
    project["save"]()
    return record


class ProviderError(RuntimeError):
    def __init__(self, message: str, definite: bool = False):
        super().__init__(message)
        self.definite = definite


def request(url: str, key: str, body: dict | None = None, timeout: int | None = None) -> dict:
    if not key:
        raise RuntimeError("Required provider key is missing; configure it locally.")
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=payload, method="POST" if body is not None else "GET",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    timeout = timeout or (180 if body is not None else 30)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ProviderError(f"Provider returned HTTP {exc.code}. Check provider console for details.", 400 <= exc.code < 500) from exc


def image_data(project: dict, record: dict) -> str:
    data = (Path(project["root"]) / record["path"]).read_bytes()
    if len(data) > 20 * 1024 * 1024:
        raise RuntimeError("Reference image exceeds the adapter 20 MB limit. Resize before submitting.")
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def download(project: dict, record: dict, kind: str, asset_id: str, url: str) -> None:
    folder = "anchors" if kind == "anchor" else ("images" if kind == "image" else "clips")
    ext = "mp4" if kind == "clip" else "png"
    name = "character-anchor" if kind == "anchor" else asset_id
    file = Path(project["root"]) / "assets" / folder / f"{name}.{ext}"
    temp = file.parent / f".{file.stem}.part.{ext}"
    file.parent.mkdir(parents=True, exist_ok=True)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=120) as response:
            temp.write_bytes(response.read())
        info = probe(temp)
        if not any(s.get("codec_type") == "video" for s in info["streams"]) or (kind == "clip" and info["duration"] <= 0):
            raise RuntimeError("Downloaded file is not valid media")
        if fingerprint(project, kind, asset_id) != record.get("fingerprint"):
            record["status"] = "stale"
            project["save"]()
            raise RuntimeError("Inputs changed while this request was running. Output cannot be registered as current.")
        os.replace(temp, file)
        record["status"] = "downloaded"
        record_asset(project, kind, asset_id, file, {"source": "byteplus-ark", "requestId": record["id"]})
    finally:
        temp.unlink(missing_ok=True)


def estimate_credits(model: str, seconds: float) -> int:
    per_second = 52.75 if "mini" in str(model).lower() else 84.75
    return round(per_second * seconds)


def plan(project: dict) -> dict:
    require_valid(project)
    videos = []
    for s in project["story"]["scenes"]:
        model = video_model_for_scene(project, s["id"])
        seconds = max(4, int(scene_duration(project, s) + 0.9999))
        needed = not current(project, "clip", s["id"])
        videos.append({"scene": s["id"], "needed": needed, "model": model,
                       "tier": "mini" if "mini" in str(model).lower() else "fast",
                       "requestedSeconds": seconds,
                       "estimatedCredits": estimate_credits(model, seconds) if needed else 0})
    return {
        "modelStrategy": (project["config"].get("video") or {}).get("modelStrategy") or "uniform",
        "images": [{"kind": "anchor", "scene": "main", "needed": not current(project, "anchor")}] +
                  [{"kind": "image", "scene": s["id"], "needed": not current(project, "image", s["id"])} for s in project["story"]["scenes"]],
        "videos": videos,
        "totalEstimatedVideoCredits": sum(v["estimatedCredits"] for v in videos),
        "gates": {stage: approved(project, stage) for stage in ("story", "anchor", "preview", "pilot")},
        "note": "No requests made. Credit estimates are reference figures. Actual billing follows provider console.",
    }


def generate_image(project: dict, kind: str, asset_id: str = "main") -> dict:
    require_valid(project)
    if current(project, kind, asset_id):
        return {"reused": True}
    if kind == "image" and (not approved(project, "story") or not approved(project, "anchor")):
        raise RuntimeError("Approve the current story and character anchor first.")
    if not os.environ.get("ARK_API_KEY"):
        raise RuntimeError("ARK_API_KEY is missing.")
    fp = fingerprint(project, kind, asset_id)
    recovering = next((r for r in project["state"]["requests"]
                       if r.get("kind") == kind and r.get("scene") == asset_id and r.get("fingerprint") == fp
                       and r.get("status") == "succeeded" and r.get("url")), None)
    if recovering:
        download(project, recovering, kind, asset_id, recovering["url"])
        return {"recovered": f"{kind}:{asset_id}"}
    scenes = project["story"]["scenes"]
    scene = next((s for s in scenes if s["id"] == asset_id), None)
    if kind == "anchor":
        prompt = project["story"]["visualBible"]["anchorDescription"] + ". Show all recurring characters full body, side by side. Clear silhouettes and accessories for consistent reuse."
    else:
        prompt = scene["imagePrompt"]
    must_keep = project["story"].get("visualBible", {}).get("mustKeep") or []
    must_keep_text = f"\nMust keep consistent: {', '.join(must_keep)}." if must_keep else ""
    body = {
        "model": project["config"]["image"]["model"],
        "prompt": f"{project['story']['stylePrefix']}\n{prompt}{must_keep_text}\nComposition aspect ratio {project['config']['artRatio']}. No text or letters.",
        "size": project["config"]["image"]["size"], "response_format": "url", "watermark": False,
    }
    if kind == "image":
        body["image"] = image_data(project, current(project, "anchor"))
    url = base_url("ARK_BASE_URL", "https://ark.ap-southeast.bytepluses.com/api/v3") + "/images/generations"
    record = reserve(project, kind, asset_id, fp, None)
    try:
        result = request(url, os.environ["ARK_API_KEY"], body)
    except ProviderError as exc:
        record["status"] = "failed" if exc.definite else "unknown"
        project["save"]()
        raise
    record["url"] = (result.get("data") or [{}])[0].get("url")
    record["usage"] = result.get("usage")
    if not record["url"]:
        record["status"] = "unknown"
        project["save"]()
        raise RuntimeError("Image response had no URL. Reconcile provider console before resubmitting.")
    record["status"] = "succeeded"
    project["save"]()
    download(project, record, kind, asset_id, record["url"])
    return {"generated": f"{kind}:{asset_id}"}


def generate_images_batch(project: dict, scenes: list | None = None) -> list:
    require_valid(project)
    scenes = scenes if scenes is not None else project["story"]["scenes"]
    limit = max(1, min(4, int((project["config"].get("image") or {}).get("maxConcurrent") or 2)))
    pending = [s for s in scenes if not current(project, "image", s["id"])]
    results = []
    for i in range(0, len(pending), limit):
        for s in pending[i:i + limit]:
            results.append(generate_image(project, "image", s["id"]))
    return results


def submit_video(project: dict, scene_id: str) -> dict:
    require_valid(project)
    if current(project, "clip", scene_id):
        return {"reused": True}
    if not approved(project, "story") or not approved(project, "anchor") or not approved(project, "preview"):
        raise RuntimeError("Approve current story, anchor and preview before animation.")
    scenes = project["story"]["scenes"]
    if scene_id != scenes[0]["id"] and not approved(project, "pilot"):
        raise RuntimeError("Review and approve the first animation before batching the rest.")
    if not os.environ.get("LAS_API_KEY"):
        raise RuntimeError("LAS_API_KEY is missing.")
    scene = next((s for s in scenes if s["id"] == scene_id), None)
    if not scene:
        raise RuntimeError("Unknown scene")
    image = current(project, "image", scene_id)
    if not image:
        raise RuntimeError("Current scene image is missing.")
    duration = max(4, int(scene_duration(project, scene) + 0.9999))
    model = video_model_for_scene(project, scene_id)
    max_duration = 30 if "2-5" in model else 15
    if duration > max_duration:
        raise RuntimeError(f"Scene {scene_id} requires {duration}s; split narration or choose a model that supports it.")
    with_audio = bool((project["config"].get("video") or {}).get("generateAudio") or (project["config"].get("voice") or {}).get("engine") == "clip-audio")
    motion = scene["motionPrompt"] + (f" Include clear, warm, gentle children's English picture-book voiceover reading: \"{scene['english']}\"" if with_audio else "")
    body = {
        "model": model,
        "content": [{"type": "text", "text": motion},
                    {"type": "image_url", "image_url": {"url": image_data(project, image)}, "role": "first_frame"}],
        "ratio": "adaptive", "duration": duration, "resolution": project["config"]["video"]["resolution"],
        "generate_audio": with_audio, "watermark": False,
    }
    url = base_url("LAS_BASE_URL", "https://operator.las.ap-southeast-1.bytepluses.com/api/v1") + "/contents/generations/tasks"
    record = reserve(project, "video", scene_id, fingerprint(project, "clip", scene_id), duration)
    try:
        result = request(url, os.environ["LAS_API_KEY"], body)
    except ProviderError as exc:
        record["status"] = "failed" if exc.definite else "unknown"
        project["save"]()
        raise
    record["taskId"] = result.get("id")
    if not record["taskId"]:
        record["status"] = "unknown"
        project["save"]()
        raise RuntimeError("Video response had no task ID. Reconcile before resubmitting.")
    record["status"] = "queued"
    project["save"]()
    return {"submitted": scene_id, "taskId": record["taskId"]}


def poll(project: dict) -> list:
    updates = []
    for record in project["state"]["requests"]:
        if record.get("kind") != "video" and record.get("status") == "succeeded" and record.get("url"):
            download(project, record, record["kind"], record["scene"], record["url"])
            updates.append({"scene": record["scene"], "status": record["status"]})
            continue
        if record.get("kind") != "video" or not record.get("taskId") or record.get("status") not in ("queued", "running", "succeeded"):
            continue
        if not os.environ.get("LAS_API_KEY"):
            raise RuntimeError("LAS_API_KEY is missing.")
        url = base_url("LAS_BASE_URL", "https://operator.las.ap-southeast-1.bytepluses.com/api/v1") + "/contents/generations/tasks/" + urllib.parse.quote(str(record["taskId"]), safe="")
        result = request(url, os.environ["LAS_API_KEY"])
        status = result.get("status")
        if status not in ("queued", "running", "succeeded", "failed", "cancelled", "expired"):
            raise RuntimeError("Unrecognized provider status. No replacement task submitted.")
        record["status"] = status
        record["usage"] = result.get("usage") or record.get("usage")
        project["save"]()
        if status == "succeeded" and (result.get("content") or {}).get("video_url"):
            download(project, record, "clip", record["scene"], result["content"]["video_url"])
        updates.append({"scene": record["scene"], "status": status})
    return updates


def resume_videos(project: dict, only: str | None = None) -> list:
    updates = poll(project)
    active = [r for r in project["state"]["requests"] if r.get("kind") == "video" and r.get("status") in ("queued", "running", "succeeded", "submitting", "unknown")]
    if any(r.get("status") in ("submitting", "unknown") for r in active):
        raise RuntimeError("A submission has uncertain status. Reconcile it before creating more tasks.")
    slots = max(0, int(project["config"]["video"]["maxConcurrent"]) - len(active))
    scenes = project["story"]["scenes"]
    selected = [s for s in scenes if s["id"] == only] if only else scenes
    if only and not selected:
        raise RuntimeError(f"Unknown scene {only}")
    for scene in selected:
        if not slots or current(project, "clip", scene["id"]) or any(r.get("scene") == scene["id"] for r in active):
            continue
        if scene["id"] != scenes[0]["id"] and not approved(project, "pilot"):
            continue
        updates.append(submit_video(project, scene["id"]))
        slots -= 1
    return updates
