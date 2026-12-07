#!/usr/bin/env python3
"""Unified CLI entry point for the English Picturebook Studio.

Commands mirror the reference workflow: init, batch-init, doctor, status,
validate, plan, preferences, approve, authorize, register, narrate, preview,
render, anchor, images, videos, poll, run, invalidate, reconcile,
setup-voice, setup-ffmpeg, export-manual-seedance-package.

All output is JSON on stdout; errors go to stderr with a nonzero exit code.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from project import (
    DEFAULTS, WorkflowLock, approved, config_for, current, merge, open_project,
    read_json, render_key, require_valid, resolve_bin, run, status, story_key,
    validate, write_json,
)
from media import import_asset, narrate, render
from provider import (
    authorize, generate_image, generate_images_batch, load_env, plan, poll,
    resume_videos,
)

SKILL_DIR = Path(__file__).resolve().parent.parent


def check_settings(config: dict) -> None:
    for key in ("artRatio", "outputRatio"):
        value = str(config.get(key, ""))
        if not re.fullmatch(r"\d{1,2}:\d{1,2}", value) or any(int(n) <= 0 for n in value.split(":")):
            raise RuntimeError(f"Invalid {key}")
    if config.get("reviewMode", "strict") not in ("strict", "fast"):
        raise RuntimeError("reviewMode must be strict or fast")
    if config.get("layout", "fullscreen") not in ("fullscreen", "storybook-card"):
        raise RuntimeError("layout must be fullscreen or storybook-card")
    voice = config.get("voice") or {}
    if voice.get("engine") not in ("import", "say", "edge-tts", "clip-audio"):
        raise RuntimeError("voice.engine must be import, say, edge-tts or clip-audio")
    if not (60 <= float(voice.get("rate", 135)) <= 300):
        raise RuntimeError("voice.rate must be 60–300 words per minute")
    image = config.get("image") or {}
    if image.get("maxConcurrent") is not None and not (1 <= int(image["maxConcurrent"]) <= 4):
        raise RuntimeError("image.maxConcurrent must be 1–4")
    video = config.get("video") or {}
    if not (1 <= int(video.get("maxConcurrent", 2)) <= 4):
        raise RuntimeError("video.maxConcurrent must be 1–4")
    if not (0 <= float(config.get("pauseSeconds", 0.6)) <= 5):
        raise RuntimeError("pauseSeconds must be 0–5")
    if not (1 <= float(config.get("minSceneSeconds", 3)) <= 30):
        raise RuntimeError("minSceneSeconds must be 1–30")
    if config.get("transitionSeconds") is not None and not (0 <= float(config["transitionSeconds"]) <= 1.5):
        raise RuntimeError("transitionSeconds must be 0–1.5")
    captions = config.get("captions") or {}
    for key in ("englishSize", "chineseSize"):
        if not (12 <= float(captions.get(key, 0)) <= 100):
            raise RuntimeError(f"Invalid caption {key}")


def approve(project: dict, stage: str) -> dict:
    require_valid(project)
    state = project["state"]
    if stage == "story-and-anchor":
        anchor = current(project, "anchor")
        if not anchor:
            raise RuntimeError("Current anchor is missing")
        state["approvals"]["story"] = story_key(project)
        state["approvals"]["anchor"] = anchor["digest"]
        project["save"]()
        return {"approved": ["story", "anchor"]}
    key = None
    if stage == "story":
        key = story_key(project)
    elif stage == "anchor":
        key = current(project, "anchor", "main") and current(project, "anchor")["digest"]
        if not key:
            raise RuntimeError("Current anchor is missing")
    elif stage == "preview":
        out = state["outputs"].get("preview")
        if not out or out.get("key") != render_key(project, "preview") or not (Path(project["root"]) / out["path"]).exists():
            raise RuntimeError("Render and review a current preview first")
        key = out["key"]
    elif stage == "pilot":
        scenes = project["story"]["scenes"]
        clip = current(project, "clip", scenes[0]["id"]) if scenes else None
        if not clip:
            raise RuntimeError("Current pilot clip is missing")
        key = clip["digest"]
    else:
        raise RuntimeError("stage must be story, anchor, story-and-anchor, preview or pilot")
    state["approvals"][stage] = key
    project["save"]()
    return {"approved": stage}


def doctor(project: dict) -> dict:
    checks = {}
    for name, exe in (("ffmpeg", resolve_bin("ffmpeg", "FFMPEG")), ("ffprobe", resolve_bin("ffprobe", "FFPROBE"))):
        try:
            checks[name] = run(exe, ["-version"]).splitlines()[0]
        except Exception:
            checks[name] = "missing"
    try:
        checks["subtitles"] = bool(re.search(r"\bass\s+V->V", run(resolve_bin("ffmpeg", "FFMPEG"), ["-hide_banner", "-filters"])))
    except Exception:
        checks["subtitles"] = False
    voice = (project["config"].get("voice") or {}).get("engine")
    if voice == "edge-tts":
        try:
            ver = run(resolve_bin("edge-tts", "EDGE_TTS"), ["--version"]).strip()
            checks["voice"] = f"edge-tts ready (preset: {(project['config']['voice']).get('preset', 'storyteller-warm')})"
        except Exception:
            checks["voice"] = "edge-tts selected but not found; run workflow.py setup-voice"
    elif voice == "clip-audio":
        checks["voice"] = "clip-audio selected (auto-extracts built-in English voiceover)"
    else:
        checks["voice"] = "Import per-scene narration, or switch to edge-tts / clip-audio"
    checks["reviewMode"] = project["config"].get("reviewMode", "strict")
    checks["font"] = (project["config"].get("captions") or {}).get("font")
    result = {
        "skillVersion": "1.0.0", "checks": checks,
        "keysPresent": {"image": bool(os.environ.get("ARK_API_KEY")), "video": bool(os.environ.get("LAS_API_KEY"))},
        "requestsMade": 0,
    }
    if checks["ffmpeg"] == "missing" or checks["ffprobe"] == "missing":
        result["fixHint"] = "Run workflow.py setup-ffmpeg to install static ffmpeg/ffprobe, or import segments/SRT into a video editor."
    result["note"] = "Local checks only; key validity, model access, billing and font glyph coverage are not remotely verified."
    return result


def advance(project: dict, until: str | None) -> dict:
    require_valid(project)
    if not approved(project, "story"):
        return status(project)
    route = (read_json(Path(project["root"]) / "brief.json", {}) or {}).get("route")
    automatic = route == "byteplus-ark"
    if until == "audio":
        if any(not current(project, "audio", s["id"]) for s in project["story"]["scenes"]):
            if (project["config"].get("voice") or {}).get("engine") == "import":
                return status(project)
            narrate(project)
        return status(project)
    if automatic:
        poll(project)
    if not current(project, "anchor"):
        if not automatic:
            return status(project)
        generate_image(project, "anchor")
    if not approved(project, "anchor"):
        return status(project)
    if any(not current(project, "image", s["id"]) for s in project["story"]["scenes"]):
        if not automatic:
            return status(project)
        generate_images_batch(project, project["story"]["scenes"])
    if until == "images":
        return status(project)
    if any(not current(project, "audio", s["id"]) for s in project["story"]["scenes"]):
        if (project["config"].get("voice") or {}).get("engine") == "import":
            return status(project)
        narrate(project)
    render(project, "preview")
    if (until != "final") or not approved(project, "preview"):
        return status(project)
    if route == "local-motion-book":
        render(project, "motion-book")
        return status(project)
    if any(not current(project, "clip", s["id"]) for s in project["story"]["scenes"]):
        if not automatic:
            return status(project)
        resume_videos(project)
    if all(current(project, "clip", s["id"]) for s in project["story"]["scenes"]):
        render(project, "final")
    return status(project)


def init_project(root: Path, title: str) -> None:
    if root.exists() and any(root.iterdir()):
        raise RuntimeError(f"Project directory is not empty: {root}")
    for folder in ("assets/anchors", "assets/images", "assets/clips", "assets/audio", "outputs"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    for keep in ("assets/anchors/.gitkeep", "assets/images/.gitkeep", "assets/clips/.gitkeep", "assets/audio/.gitkeep"):
        (root / keep).write_text("", encoding="utf-8")
    write_json(root / "brief.json", {
        "schemaVersion": 1, "title": title, "audienceAge": "4-8", "englishLevel": "CEFR pre-A1 to A1",
        "profile": "vertical-short", "route": "manual-seedance", "theme": "", "sourceRights": "original",
    })
    write_json(root / "storyboard.json", {
        "schemaVersion": 2, "title": title, "sceneCount": 5, "profile": "vertical-short",
        "stylePrefix": ("Children's picture-book illustration, wax crayon and colored-pencil cartoon, cute rounded simple shapes, "
                        "bright yet soft colors, visible directional crayon strokes, grainy uneven coloring, clear paper texture, "
                        "short repeated scribble strokes in grass and backgrounds. Warm, playful atmosphere. "
                        "No text, letters, logos, watermarks, or interface elements."),
        "visualBible": {"anchorDescription": "", "mustKeep": ["rounded silhouettes", "wax crayon texture", "no on-screen text"]},
        "scenes": [],
    })
    write_json(root / "workflow-state.json", {
        "schemaVersion": 2, "approvals": {}, "assets": {}, "requests": [], "grants": [], "outputs": {},
    })


def setup_voice() -> dict:
    try:
        ver = run(resolve_bin("edge-tts", "EDGE_TTS"), ["--version"]).strip()
        return {"status": "already-installed", "engine": "edge-tts", "version": ver,
                "presets": ["storyteller-warm", "kid-cute", "british-gentle", "bilingual-dialogue"]}
    except Exception:
        py = "python" if os.name == "nt" else "python3"
        try:
            run(py, ["-m", "pip", "install", "--user", "-U", "edge-tts"])
        except Exception:
            run(py, ["-m", "pip", "install", "-U", "edge-tts"])
        return {"status": "installed", "engine": "edge-tts",
                "presets": ["storyteller-warm", "kid-cute", "british-gentle", "bilingual-dialogue"]}


def setup_ffmpeg(local: bool = False, force_static: bool = False) -> dict:
    """Best-effort FFmpeg setup: env/PATH check, winget on Windows, static build elsewhere."""
    checks = {}
    for name in ("ffmpeg", "ffprobe"):
        found = resolve_bin(name, name.upper())
        try:
            checks[name] = run(found, ["-version"]).splitlines()[0]
        except Exception:
            checks[name] = "missing"
    if all(v != "missing" for v in checks.values()):
        return {"status": "already-installed", "checks": checks}
    target = Path.home() / ".local" / "bin"
    if os.name == "nt":
        try:
            run("winget", ["install", "-e", "--id", "Gyan.FFmpeg", "--accept-source-agreements", "--accept-package-agreements"])
            return {"status": "installed-via-winget", "note": "Restart the terminal if ffmpeg is not immediately on PATH."}
        except Exception:
            return {"status": "manual-install-required", "checks": checks,
                    "note": "Download from https://www.gyan.dev/ffmpeg/builds/ and place ffmpeg.exe + ffprobe.exe on PATH or ~/.local/bin."}
    return {"status": "manual-install-required", "checks": checks,
            "note": "Install ffmpeg/ffprobe via your package manager or static build, then re-run doctor."}


def export_manual_package(storyboard_path: Path) -> Path:
    story = read_json(storyboard_path, {}) or {}
    report = validate(story)
    if not report["valid"]:
        raise RuntimeError("\n".join(report["errors"]))
    scenes = story.get("scenes") or []
    total = sum(float(s.get("durationSeconds") or 0) for s in scenes)
    lines = [f"# {story.get('title')} — Manual Seedance Package", "",
             f"Profile: {story.get('profile')} · {len(scenes)} scenes · {total} seconds", "",
             "## Before generating", "",
             f"Anchor description: {(story.get('visualBible') or {}).get('anchorDescription')}",
             "Generate and approve the anchor first. Reuse it for every recurring character scene. Import returned assets with workflow.py register; files alone are not reviewed/current.", "",
             "## Scenes"]
    must_keep = (story.get("visualBible") or {}).get("mustKeep") or []
    must_keep_text = f"\nMust keep consistent: {', '.join(must_keep)}." if must_keep else ""
    for scene in scenes:
        lines += ["", f"### {scene['id']} · {scene['title']}", "",
                  f"**English:** {scene['english']}", "",
                  f"**中文：** {scene['chinese']}", "",
                  f"**Keywords:** {json.dumps(scene.get('keywords') or scene.get('focusWords') or [], ensure_ascii=False)}", "",
                  "**Image prompt**", "",
                  f"{story.get('stylePrefix')}\n\n{scene['imagePrompt']}{must_keep_text}", "",
                  f"Save as: `assets/images/{scene['id']}.png`", "",
                  f"**Image-to-video prompt · {scene['durationSeconds']}s**", "", scene["motionPrompt"], "",
                  f"Save as: `assets/clips/{scene['id']}.mp4`"]
    output_dir = storyboard_path.parent / "outputs"
    output_dir.mkdir(parents=True, exist_ok=True)
    out = output_dir / "seedance-package.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="workflow.py", description="English Picturebook Studio workflow")
    sub = parser.add_subparsers(dest="command")
    for cmd in ("init", "batch-init", "doctor", "status", "validate", "plan", "preferences", "approve",
                "authorize", "register", "narrate", "preview", "render", "anchor", "images", "videos",
                "poll", "run", "invalidate", "reconcile"):
        p = sub.add_parser(cmd)
        p.add_argument("project", nargs="?", help="project directory")
        p.add_argument("--title")
        p.add_argument("--themes")
        p.add_argument("--themes-file")
        p.add_argument("--route")
        p.add_argument("--reuse")
        p.add_argument("--preferences")
        p.add_argument("--fast", action="store_true")
        p.add_argument("--voice-preset")
        p.add_argument("--clip-audio", action="store_true")
        p.add_argument("--no-burn-captions", action="store_true")
        p.add_argument("--layout")
        p.add_argument("--from", dest="from_file")
        p.add_argument("--save-to")
        p.add_argument("--stage")
        p.add_argument("--confirm", action="store_true")
        p.add_argument("--images", type=int, default=0)
        p.add_argument("--videos", type=int, default=0)
        p.add_argument("--seconds", type=int, default=0)
        p.add_argument("--attempts", type=int, default=2)
        p.add_argument("--kind")
        p.add_argument("--scene")
        p.add_argument("--file")
        p.add_argument("--all", action="store_true")
        p.add_argument("--motion-book", action="store_true")
        p.add_argument("--until")
        p.add_argument("--watch", action="store_true")
        p.add_argument("--max-wait", type=int, default=50)
        p.add_argument("--request")
        p.add_argument("--task")
        p.add_argument("--url")
        p.add_argument("--verified-not-created", action="store_true")
    sub.add_parser("setup-voice")
    sp = sub.add_parser("setup-ffmpeg")
    sp.add_argument("--local", action="store_true")
    sp.add_argument("--static", action="store_true")
    ep = sub.add_parser("export-manual-seedance-package")
    ep.add_argument("project")
    return parser


def main(argv: list[str] | None = None) -> dict:
    argv = argv if argv is not None else sys.argv[1:]
    args = build_parser().parse_args(argv)
    cmd = args.command
    if not cmd:
        raise RuntimeError("Usage: workflow.py <command> <project> [options]")
    if cmd == "setup-voice":
        return setup_voice()
    if cmd == "setup-ffmpeg":
        return setup_ffmpeg(bool(args.local), bool(args.static))
    if cmd == "export-manual-seedance-package":
        return {"path": str(export_manual_package(Path(args.project).resolve()))}
    if not args.project:
        raise RuntimeError(f"{cmd} requires a project directory")

    root = Path(args.project).resolve()
    if cmd == "init":
        previous = open_project(Path(args.reuse).resolve()) if args.reuse else None
        saved = read_json(Path(args.preferences).resolve()) if args.preferences else (previous["config"] if previous else None)
        if args.preferences and saved is None:
            raise RuntimeError("Preferences file not found")
        if args.route and args.route not in ("manual-seedance", "byteplus-ark", "local-motion-book"):
            raise RuntimeError("Unknown route")
        config = merge(DEFAULTS, saved or {})
        if args.fast:
            config["reviewMode"] = "fast"
            config["endingCard"] = True
        if args.voice_preset:
            config["voice"]["engine"] = "edge-tts"
            config["voice"]["preset"] = args.voice_preset
        if args.clip_audio:
            config["voice"]["engine"] = "clip-audio"
            config["video"]["generateAudio"] = True
        if args.no_burn_captions:
            config["captions"]["burnIn"] = False
        if args.layout:
            config["layout"] = args.layout
        check_settings(config)
        init_project(root, args.title or "Untitled picturebook")
        write_json(root / "preferences.json", config)
        brief = read_json(root / "brief.json", {})
        if args.route:
            brief["route"] = args.route
        elif previous:
            brief["route"] = (read_json(Path(previous["root"]) / "brief.json", {}) or {}).get("route", "manual-seedance")
        write_json(root / "brief.json", brief)
        anchor_reused = False
        if previous:
            story = read_json(root / "storyboard.json", {})
            story["stylePrefix"] = previous["story"]["stylePrefix"]
            story["visualBible"] = previous["story"]["visualBible"]
            write_json(root / "storyboard.json", story)
            if approved(previous, "anchor"):
                target = open_project(root)
                import_asset(target, "anchor", "main", Path(previous["root"]) / current(previous, "anchor")["path"])
                target["state"]["approvals"]["anchor"] = current(target, "anchor")["digest"]
                target["save"]()
                anchor_reused = True
        return {"project": str(root), "preferencesReused": bool(saved), "anchorReused": anchor_reused,
                "nextAction": "Write an original storyboard, then validate and review it."}

    if cmd == "batch-init":
        themes = []
        if args.themes_file:
            loaded = read_json(Path(args.themes_file).resolve())
            if not isinstance(loaded, list) or not loaded:
                raise RuntimeError("--themes-file must contain a non-empty JSON array")
            themes = loaded
        elif isinstance(args.themes, str):
            themes = [t.strip() for t in args.themes.split("|") if t.strip()]
        if not themes:
            raise RuntimeError('Provide --themes "Title 1|Title 2" or --themes-file')
        root.mkdir(parents=True, exist_ok=True)
        created = []
        for i, item in enumerate(themes):
            item = {"title": item, "theme": item} if isinstance(item, str) else item
            slug = re.sub(r"[^a-z0-9\u4e00-\u9fa5]+", "-", str(item.get("slug") or item.get("title") or f"episode-{i+1}").lower()).strip("-") or f"episode-{i+1}"
            directory = root / f"{i+1:02d}-{slug}"
            cmd_args = ["init", str(directory), "--title", item.get("title") or f"Episode {i+1}"]
            if args.reuse:
                cmd_args += ["--reuse", args.reuse]
            if args.preferences:
                cmd_args += ["--preferences", args.preferences]
            if args.route:
                cmd_args += ["--route", args.route]
            if args.fast:
                cmd_args.append("--fast")
            res = main(cmd_args)
            if item.get("theme"):
                brief = read_json(directory / "brief.json", {})
                brief["theme"] = item["theme"]
                write_json(directory / "brief.json", brief)
            created.append({"title": item.get("title"), "project": res["project"], "anchorReused": res["anchorReused"]})
        return {"batchRoot": str(root), "count": len(created), "created": created,
                "nextAction": "Draft storyboard.json for each episode, then validate and preview."}

    load_env(root)
    project = open_project(root)
    check_settings(project["config"])
    if cmd == "status":
        return status(project)
    if cmd == "doctor":
        return doctor(project)
    if cmd == "validate":
        return validate(project["story"])
    if cmd == "plan":
        return plan(project)

    with WorkflowLock(project):
        if cmd == "preferences":
            if args.from_file:
                changes = read_json(Path(args.from_file).resolve())
                if changes is None:
                    raise RuntimeError("Settings file not found")
                config = merge(project["config"], changes)
                check_settings(config)
                write_json(root / "preferences.json", config)
            if args.save_to:
                write_json(Path(args.save_to).resolve(), open_project(root)["config"])
            return open_project(root)["config"]
        if cmd == "approve":
            return approve(project, args.stage)
        if cmd == "authorize":
            if not args.confirm:
                raise RuntimeError("authorize requires --confirm after the user approved the displayed plan")
            return authorize(project, {"images": args.images, "videos": args.videos, "seconds": args.seconds, "attempts": args.attempts})
        if cmd == "register":
            if not args.kind or not args.file:
                raise RuntimeError("register requires --kind and --file")
            return {"saved": str(import_asset(project, args.kind, args.scene or "main", args.file))}
        if cmd == "narrate":
            return narrate(project)
        if cmd == "preview":
            return render(project, "preview")
        if cmd == "render":
            return render(project, "motion-book" if args.motion_book else "final")
        if cmd == "anchor":
            return generate_image(project, "anchor")
        if cmd == "images":
            scenes = [s for s in project["story"]["scenes"] if s["id"] == args.scene] if args.scene else project["story"]["scenes"]
            if not scenes:
                raise RuntimeError("Unknown scene")
            return generate_images_batch(project, scenes)
        if cmd == "videos":
            return resume_videos(project, args.scene)
        if cmd == "poll":
            return poll(project)
        if cmd == "invalidate":
            if args.kind == "image":
                kinds = {"image", "clip"}
            elif args.kind == "anchor":
                kinds = {"anchor", "image", "clip"}
            elif args.kind == "audio":
                kinds = {"audio", "clip"}
            elif args.kind == "clip":
                kinds = {"clip"}
            else:
                kinds = set()
            if not kinds:
                raise RuntimeError("Specify --kind anchor|image|audio|clip")
            all_scenes = bool(args.all) or args.kind == "anchor"
            if not all_scenes and not any(s["id"] == args.scene for s in project["story"]["scenes"]):
                raise RuntimeError("Specify an existing --scene or pass --all")
            for key, asset in project["state"]["assets"].items():
                if key.split(":")[0] in kinds and (all_scenes or key.endswith(f":{args.scene}")):
                    asset["fingerprint"] = "invalidated"
            for request in project["state"]["requests"]:
                if (request.get("status") == "downloaded"
                        and (all_scenes or request.get("scene") == args.scene)
                        and (request.get("kind") in kinds or (request.get("kind") == "video" and "clip" in kinds))):
                    request["status"] = "superseded"
            project["save"]()
            return status(project)
        if cmd == "reconcile":
            record = next((r for r in project["state"]["requests"] if r.get("id") == args.request), None)
            if not record or record.get("status") not in ("unknown", "submitting"):
                raise RuntimeError("Choose an uncertain request from workflow-state.json.")
            if record.get("kind") == "video" and args.task:
                record["taskId"] = args.task
                record["status"] = "queued"
            elif record.get("kind") != "video" and args.url:
                parsed = __import__("urllib.parse", fromlist=["urlparse"]).urlparse(args.url)
                if parsed.scheme != "https" or parsed.username or parsed.password:
                    raise RuntimeError("Use the provider HTTPS output URL")
                record["url"] = args.url
                record["status"] = "succeeded"
            elif args.verified_not_created:
                record["status"] = "failed"
            else:
                raise RuntimeError("Verify the provider console, then supply --task, --url or --verified-not-created.")
            project["save"]()
            return {"reconciled": record["id"], "status": record["status"]}
        if cmd == "run":
            if args.until and args.until not in ("images", "audio", "preview", "final"):
                raise RuntimeError("--until must be images, audio, preview or final")
            max_wait = args.max_wait
            if not (1 <= max_wait <= 55):
                raise RuntimeError("--max-wait must be 1–55 seconds")
            deadline = time.time() + max_wait
            result = advance(project, args.until)
            while args.watch and time.time() + 5 < deadline and any(r.get("status") in ("queued", "running", "succeeded") for r in project["state"]["requests"]):
                print("Waiting for generation; completed work and task IDs are saved.", file=sys.stderr)
                time.sleep(5)
                poll(project)
                result = advance(project, args.until)
            return result
        raise RuntimeError(f"Unknown command {cmd}")


if __name__ == "__main__":
    try:
        value = main()
        print(json.dumps(value, ensure_ascii=False, indent=2))
        if isinstance(value, dict) and value.get("valid") is False:
            sys.exit(1)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
