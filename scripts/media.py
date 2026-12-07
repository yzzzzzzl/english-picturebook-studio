"""Media import, narration, subtitle generation and FFmpeg rendering.

Rewritten from scratch in Python. All FFmpeg filter graphs follow the original
reference so preview/final/motion-book output stays functionally identical.
"""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

from project import (
    VOICE_PRESETS, SKILL_DIR, current, record_asset, scene_duration, render_key,
    run, probe, write_json, require_valid, digest, resolve_bin,
)


def ffmpeg(args: list, cwd: Path | None = None) -> str:
    return run(resolve_bin("ffmpeg", "FFMPEG"), ["-hide_banner", "-loglevel", "error", "-y"] + [str(a) for a in args],
               {"cwd": str(cwd)} if cwd else None)


def import_asset(project: dict, kind: str, asset_id: str, source: str | Path) -> Path:
    if kind not in ("anchor", "image", "audio", "clip", "music"):
        raise RuntimeError("kind must be anchor, image, audio, clip or music")
    scenes = project.get("story", {}).get("scenes") or []
    if kind not in ("anchor", "music") and not any(s.get("id") == asset_id for s in scenes):
        raise RuntimeError(f"Unknown scene {asset_id}")
    if kind == "image" and not current(project, "anchor"):
        raise RuntimeError("Register a current anchor before scene images.")
    if kind == "clip" and not current(project, "image", asset_id):
        raise RuntimeError("Register the current scene image before its clip.")

    source = Path(source).resolve()
    info = probe(source)
    media_type = "audio" if kind in ("audio", "music") else "video"
    if not any(s.get("codec_type") == media_type for s in info["streams"]):
        raise RuntimeError(f"Source has no {media_type} stream")
    folder = {"anchor": "anchors", "image": "images", "audio": "audio", "clip": "clips", "music": "audio"}[kind]
    ext = "png" if kind in ("anchor", "image") else ("mp4" if kind == "clip" else "wav")
    name = "character-anchor" if kind == "anchor" else ("music" if kind == "music" else asset_id)
    file = Path(project["root"]) / "assets" / folder / f"{name}.{ext}"
    file.parent.mkdir(parents=True, exist_ok=True)
    temp = file.parent / f".{name}.{os.getpid()}.{ext}"
    has_audio = any(s.get("codec_type") == "audio" for s in info["streams"])
    keep_clip_audio = kind == "clip" and has_audio and (
        (project["config"].get("voice") or {}).get("engine") == "clip-audio"
        or (project["config"].get("video") or {}).get("generateAudio"))
    try:
        if kind in ("anchor", "image"):
            ffmpeg(["-i", str(source), "-frames:v", "1", str(temp)])
        elif kind == "clip":
            ffmpeg(["-i", str(source), "-map", "0:v:0", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", str(temp)])
        else:
            ffmpeg(["-i", str(source), "-vn", "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(temp)])
        if kind in ("audio", "clip", "music") and probe(temp)["duration"] <= 0:
            raise RuntimeError("Source duration must be positive")
        os.replace(temp, file)
    finally:
        temp.unlink(missing_ok=True)
    if kind != "music":
        record_asset(project, kind, "main" if kind == "anchor" else asset_id, file, {"source": "import"})
    if keep_clip_audio:
        import_asset(project, "audio", asset_id, source)
    return file


def resolve_voice(project: dict, scene: dict, engine: str) -> str:
    voice_cfg = project["config"].get("voice") or {}
    preset = VOICE_PRESETS.get(voice_cfg.get("preset") or "storyteller-warm", VOICE_PRESETS["storyteller-warm"])
    speakers = {**(preset.get("speakers") or {}), **(voice_cfg.get("speakers") or {})}
    return (scene.get("voice")
            or (scene.get("speaker") and speakers.get(scene["speaker"]))
            or voice_cfg.get("name")
            or (preset["name"] if engine == "edge-tts" else ""))


def narrate(project: dict) -> dict:
    require_valid(project)
    voice_cfg = project["config"].get("voice") or {}
    engine = voice_cfg.get("engine")
    if engine == "clip-audio":
        return {"generated": [], "engine": "clip-audio",
                "note": "Using built-in English voiceover from animated video clips (auto-extracted when clips are registered)."}
    if engine not in ("say", "edge-tts"):
        raise RuntimeError("No TTS service configured. Select edge-tts, clip-audio, macOS say, or import audio per scene.")
    if engine == "say" and platform_system() != "Darwin":
        raise RuntimeError("The say engine requires macOS. Use edge-tts or import audio.")
    generated = []
    for scene in project["story"]["scenes"]:
        if current(project, "audio", scene["id"]):
            continue
        voice_name = resolve_voice(project, scene, engine)
        audio_dir = Path(project["root"]) / "assets/audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        if engine == "edge-tts":
            target = audio_dir / f"{scene['id']}.mp3"
            pct = max(-50, min(100, round(((voice_cfg.get("rate", 135) - 145) / 145) * 100)))
            rate_flag = f"+{pct}%" if pct >= 0 else f"{pct}%"
            try:
                run(resolve_bin("edge-tts", "EDGE_TTS"), [
                    "--voice", voice_name, f"--rate={rate_flag}", "--text", scene["english"],
                    "--write-media", str(target),
                ])
                import_asset(project, "audio", scene["id"], target)
                generated.append(scene["id"])
            finally:
                target.unlink(missing_ok=True)
        else:
            target = audio_dir / f"{scene['id']}.aiff"
            text_file = audio_dir / f"{scene['id']}.txt"
            text_file.write_text(scene["english"], encoding="utf-8")
            args = ["-r", str(voice_cfg.get("rate", 135)), "-f", str(text_file), "-o", str(target)]
            if voice_name:
                args = ["-v", voice_name] + args
            try:
                run("say", args)
                import_asset(project, "audio", scene["id"], target)
                generated.append(scene["id"])
            finally:
                target.unlink(missing_ok=True)
                text_file.unlink(missing_ok=True)
    return {"generated": generated, "engine": engine,
            "note": "Free Edge neural voice; no paid TTS API key required." if engine == "edge-tts" else "Local system voice."}


def platform_system() -> str:
    import platform
    return platform.system()


def timestamp(seconds: float, ass: bool = False) -> str:
    units = 100 if ass else 1000
    t = round(seconds * units)
    h, t = divmod(t, 3600 * units)
    m, t = divmod(t, 60 * units)
    s, f = divmod(t, units)
    if ass:
        return f"{h}:{m:02d}:{s:02d}.{f:02d}"
    return f"{h:02d}:{m:02d}:{s:02d},{f:03d}"


def clean(text: Any) -> str:
    return re.sub(r"[\r\n]+", " ", re.sub(r"[\\{}]", "", str(text)))


def wrap(text: str, max_len: int, chinese: bool = False) -> str:
    text = clean(text)
    if chinese:
        no_start = set("。，、！？；：”’》）】.,!?;:")
        lines: list[str] = []
        line = ""
        for ch in text:
            if len(line) >= max_len and ch not in no_start:
                lines.append(line)
                line = ch
            else:
                line += ch
        if line:
            lines.append(line)
        return "\\N".join(lines)
    lines = [""]
    for word in text.split():
        last = len(lines) - 1
        if len(lines[last]) + len(word) + 1 > max_len and lines[last]:
            lines.append(word)
        else:
            lines[last] += (" " if lines[last] else "") + word
    return "\\N".join(lines)


def resolve_font_dir(project: dict) -> Path | None:
    custom = (project["config"].get("captions") or {}).get("fontDir")
    if custom and Path(custom).exists():
        return Path(custom)
    bundled = SKILL_DIR / "assets/fonts"
    if bundled.exists() and any(p.suffix.lower() in (".ttf", ".otf", ".ttc") for p in bundled.iterdir()):
        return bundled
    return None


def ass_filter(caption_name: str, font_dir: Path | None) -> str:
    if not font_dir:
        return f"ass={caption_name}"
    escaped = str(font_dir).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return f"ass={caption_name}:fontsdir='{escaped}'"


def ass_header(width: int, height: int, captions: dict, fullscreen: bool = True) -> str:
    scale = width / 1080
    fmt = ("[Script Info]\nScriptType: v4.00+\nPlayResX: {w}\nPlayResY: {h}\nWrapStyle: 2\n"
           "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
           "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, "
           "Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n")
    if fullscreen:
        styles = (
            f"Style: English,{clean(captions['font'])},{captions['englishSize'] * scale},&H00B8F3FF,&H00B8F3FF,&H00101B2B,&H80000000,-1,0,0,0,100,100,0.5,0,1,{5.5 * scale},{2.5 * scale},2,{56 * scale},{56 * scale},{round(height * .165)},1\n"
            f"Style: Chinese,{clean(captions['font'])},{captions['chineseSize'] * scale},&H00FFFFFF,&H00FFFFFF,&H00101B2B,&H80000000,-1,0,0,0,100,100,0.5,0,1,{4.5 * scale},{2.0 * scale},2,{56 * scale},{56 * scale},{round(height * .11)},1\n"
            f"Style: CardTitle,{clean(captions['font'])},{96 * scale},&H00B8F3FF,&H00B8F3FF,&H00101B2B,&H80000000,-1,0,0,0,100,100,1,0,1,{5.5 * scale},{2.5 * scale},5,{60 * scale},{60 * scale},0,1\n"
            f"Style: CardWords,{clean(captions['font'])},{66 * scale},&H00FFFFFF,&H00FFFFFF,&H00101B2B,&H80000000,-1,0,0,0,100,100,1,0,1,{4.5 * scale},{2.2 * scale},5,{60 * scale},{60 * scale},0,1\n"
        )
    else:
        styles = (
            f"Style: English,{clean(captions['font'])},{captions['englishSize'] * scale},&H00352F27,&H00352F27,&H00FFF8EF,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,2,{40 * scale},{40 * scale},{height * .14},1\n"
            f"Style: Chinese,{clean(captions['font'])},{captions['chineseSize'] * scale},&H006E6459,&H006E6459,&H00FFF8EF,&H00000000,0,0,0,0,100,100,0,0,1,0,0,2,{40 * scale},{40 * scale},{height * .065},1\n"
            f"Style: CardTitle,{clean(captions['font'])},{84 * scale},&H00352F27,&H00352F27,&H00FFF8EF,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,5,{40 * scale},{40 * scale},0,1\n"
            f"Style: CardWords,{clean(captions['font'])},{56 * scale},&H006E6459,&H006E6459,&H00FFF8EF,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,{40 * scale},{40 * scale},0,1\n"
        )
    return (fmt.format(w=width, h=height) + styles +
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")


def build_timeline(project: dict, mode: str) -> dict:
    require_valid(project)
    position = 0.0
    rows = []
    for scene in project["story"]["scenes"]:
        image = current(project, "image", scene["id"])
        audio = current(project, "audio", scene["id"])
        if not image or not audio:
            raise RuntimeError(f"{scene['id']}: current image and narration are required. Register imported assets first.")
        clip = current(project, "clip", scene["id"]) if mode == "final" else None
        if mode == "final" and not clip:
            raise RuntimeError(f"{scene['id']}: current animation clip required. Use preview or motion-book explicitly.")
        dur = int(scene_duration(project, scene) * 30 + 0.9999) / 30
        rows.append({
            "id": scene["id"], "start": position, "end": position + dur, "duration": dur,
            "english": scene["english"], "chinese": scene["chinese"],
            "image": image["path"], "audio": audio["path"], "clip": clip["path"] if clip else None,
        })
        position += dur
    return {"schemaVersion": 2, "title": project["story"]["title"], "mode": mode, "fps": 30,
            "totalDurationSeconds": position, "outputRatio": project["config"]["outputRatio"], "scenes": rows}


def render(project: dict, mode: str = "preview") -> dict:
    if mode not in ("preview", "final", "motion-book"):
        raise RuntimeError("Unknown render mode")
    timeline = build_timeline(project, mode)
    key = render_key(project, mode)
    previous = project["state"]["outputs"].get(mode)
    if previous and previous.get("key") == key and previous.get("digest") == digest(Path(project["root"]) / previous["path"]):
        return {**previous, "reused": True}
    rw, rh = [int(x) for x in project["config"]["outputRatio"].split(":")]
    if not rw or not rh or not (0.4 <= rw / rh <= 2.5):
        raise RuntimeError("Invalid outputRatio")
    width = 540 if mode == "preview" else 1080
    height = round(width * rh / rw / 2) * 2
    fullscreen = (project["config"].get("layout") or "fullscreen") == "fullscreen"
    captions = project["config"].get("captions") or {}
    burn_in = captions.get("burnIn") is not False
    art_height = height if fullscreen else int(height * .73 / 2) * 2
    output = Path(project["root"]) / "outputs"
    work = output / ".render" / f"{mode}-{key[:12]}"
    work.mkdir(parents=True, exist_ok=True)
    segments: list[str] = []
    font_dir = resolve_font_dir(project)
    tr_base = max(0.0, min(1.0, float(project["config"].get("transitionSeconds", 0.3))))

    for scene_index, scene in enumerate(timeline["scenes"]):
        name = f"{scene['id']}.mp4"
        caption_name = f"{scene['id']}.ass"
        header = ass_header(width, height, captions, fullscreen)
        cap = (header +
               f"Dialogue: 0,0:00:00.00,{timestamp(scene['duration'], True)},English,,0,0,0,,{wrap(scene['english'], 22)}\n"
               f"Dialogue: 0,0:00:00.00,{timestamp(scene['duration'], True)},Chinese,,0,0,0,,{wrap(scene['chinese'], 15, True)}\n")
        (work / caption_name).write_text(cap, encoding="utf-8")
        visual = Path(project["root"]) / (scene["clip"] or scene["image"])
        inputs = ["-i", str(visual)] if scene["clip"] else ["-loop", "1", "-framerate", "30", "-i", str(visual)]
        total_frames = max(30, round(scene["duration"] * 30))
        move = scene_index % 4
        if move == 0:
            motion = f"z='min(1+0.10*on/{total_frames},1.10)':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2'"
        elif move == 1:
            motion = f"z='max(1.10-0.10*on/{total_frames},1.0)':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2'"
        elif move == 2:
            motion = f"z='1.08':x='(iw-iw/zoom)*on/{total_frames}':y='ih/2-ih/zoom/2'"
        else:
            motion = f"z='1.08':x='(iw-iw/zoom)*(1-on/{total_frames})':y='ih/2-ih/zoom/2'"
        zoom = f",zoompan={motion}:d=1:s={width}x{art_height}:fps=30" if mode == "motion-book" else ""
        if fullscreen:
            fit = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}{zoom},setsar=1,fps=30"
        else:
            fit = (f"scale={width}:{art_height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                   f"pad={width}:{art_height}:(ow-iw)/2:(oh-ih)/2:color=0xfff8ef{zoom},"
                   f"pad={width}:{height}:0:0:color=0xfff8ef,setsar=1,fps=30")
        pacing = f",tpad=stop_mode=clone:stop_duration={scene['duration']}"
        if scene["clip"]:
            clip_dur = probe(visual)["duration"]
            if 0 < clip_dur < scene["duration"] and scene["duration"] / clip_dur <= 1.25:
                pacing = f",setpts={scene['duration'] / clip_dur:.4f}*PTS,tpad=stop_mode=clone:stop_duration=0.25"
        tr = min(tr_base, scene["duration"] / 4)
        v_fade = f",fade=t=in:st=0:d={tr:.2f},fade=t=out:st={max(0, scene['duration'] - tr):.2f}:d={tr:.2f}" if tr > 0 else ""
        a_fade = f",afade=t=in:st=0:d=0.05,afade=t=out:st={max(0, scene['duration'] - 0.08):.2f}:d=0.08" if tr > 0 else ""
        if fullscreen and burn_in:
            sub_vignette = (",drawbox=x=0:y=ih*0.66:w=iw:h=ih*0.34:color=black@0.12:t=fill"
                            ",drawbox=x=0:y=ih*0.76:w=iw:h=ih*0.24:color=black@0.14:t=fill"
                            ",drawbox=x=0:y=ih*0.86:w=iw:h=ih*0.14:color=black@0.14:t=fill")
        sub_filter = f"{sub_vignette},{ass_filter(caption_name, font_dir)}" if burn_in else ""
        vf = f"{fit}{pacing}{sub_filter}{v_fade}"
        target = work / name
        ffmpeg(inputs + ["-i", str(Path(project["root"]) / scene["audio"]), "-vf", vf, "-af",
                f"loudnorm=I=-18:TP=-2:LRA=7,apad,atrim=duration={scene['duration']}{a_fade}",
                "-map", "0:v:0", "-map", "1:a:0", "-t", str(scene["duration"]),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "26" if mode == "preview" else "20",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "2", str(target)], cwd=work)
        segments.append(name)

    extra_duration = 0.0
    focus_words = project["story"].get("focusWords")
    if project["config"].get("endingCard") and isinstance(focus_words, list) and focus_words:
        card_duration = 3.5
        card_ass = "ending-card.ass"
        card_mp4 = "ending-card.mp4"
        header = ass_header(width, height, captions, fullscreen)
        words = "  ·  ".join(clean(w) for w in focus_words)
        title_y = round(height * 0.42)
        words_y = round(height * 0.54)
        cx = round(width / 2)
        (work / card_ass).write_text(
            header +
            f"Dialogue: 0,0:00:00.00,{timestamp(card_duration, True)},CardTitle,,0,0,0,,{{\\pos({cx},{title_y})}}Today's Words\n"
            f"Dialogue: 0,0:00:00.00,{timestamp(card_duration, True)},CardWords,,0,0,0,,{{\\pos({cx},{words_y})}}{wrap(words, 24)}\n",
            encoding="utf-8")
        v_fade = f",fade=t=in:st=0:d={tr_base:.2f},fade=t=out:st={card_duration - tr_base:.2f}:d={tr_base:.2f}" if tr_base > 0 else ""
        last_img = Path(project["root"]) / timeline["scenes"][-1]["image"]
        bg_inputs = (["-loop", "1", "-framerate", "30", "-i", str(last_img)] if fullscreen
                     else ["-f", "lavfi", "-i", f"color=c=0xfff8ef:s={width}x{height}:r=30:d={card_duration}"])
        bg_filter = ("scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},gblur=sigma=22,"
                     "eq=brightness=-0.16,setsar=1,fps=30,").format(w=width, h=height) if fullscreen else ""
        ffmpeg(bg_inputs + ["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={card_duration}",
                "-vf", f"{bg_filter}{ass_filter(card_ass, font_dir)}{v_fade}", "-t", str(card_duration),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "26" if mode == "preview" else "20",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "2", str(work / card_mp4)], cwd=work)
        segments.append(card_mp4)
        extra_duration = card_duration

    expected_total = timeline["totalDurationSeconds"] + extra_duration
    (work / "segments.txt").write_text("\n".join(f"file '{s}'" for s in segments), encoding="utf-8")
    joined = work / "joined.mp4"
    ffmpeg(["-f", "concat", "-safe", "1", "-i", "segments.txt", "-c", "copy", "-movflags", "+faststart", str(joined)], cwd=work)
    target = output / f"{mode}.mp4"
    finished = work / "finished.mp4"
    music = Path(project["root"]) / "assets/audio/music.wav"
    if music.exists():
        ffmpeg(["-i", str(joined), "-stream_loop", "-1", "-i", str(music),
                "-filter_complex", "[1:a]volume=0.12[bg];[0:a][bg]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]",
                "-map", "0:v:0", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-t", str(expected_total),
                "-movflags", "+faststart", str(finished)])
    else:
        shutil.copyfile(joined, finished)
    info = probe(finished)
    if (not any(s.get("codec_type") == "video" for s in info["streams"])
            or not any(s.get("codec_type") == "audio" for s in info["streams"])
            or abs(info["duration"] - expected_total) > .35):
        raise RuntimeError("Rendered output did not pass stream/duration verification")
    os.replace(finished, target)

    cover_target = output / "cover.png"
    cover_ass = "cover.ass"
    (work / cover_ass).write_text(
        ass_header(width, height, captions, fullscreen) +
        f"Dialogue: 0,0:00:00.00,0:00:01.00,English,,0,0,0,,{wrap(project['story']['title'], 26)}\n", encoding="utf-8")
    if fullscreen:
        cover_fit = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,{ass_filter(cover_ass, font_dir)}"
    else:
        cover_fit = (f"scale={width}:{art_height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                     f"pad={width}:{art_height}:(ow-iw)/2:(oh-ih)/2:color=0xfff8ef,"
                     f"pad={width}:{height}:0:0:color=0xfff8ef,setsar=1,{ass_filter(cover_ass, font_dir)}")
    ffmpeg(["-i", str(Path(project["root"]) / timeline["scenes"][0]["image"]), "-vf", cover_fit,
            "-frames:v", "1", str(cover_target)], cwd=work)

    for language in ("en", "zh", "bilingual"):
        body = "\n".join(
            f"{index + 1}\n{timestamp(s['start'])} --> {timestamp(s['end'])}\n"
            f"{s['english'] if language == 'en' else s['chinese'] if language == 'zh' else s['english'] + chr(10) + s['chinese']}\n"
            for index, s in enumerate(timeline["scenes"]))
        (output / f"{mode}.{language}.srt").write_text(body, encoding="utf-8")
    write_json(output / f"{mode}.timeline.json", {**timeline, "totalDurationSeconds": expected_total, "endingCard": extra_duration > 0})
    segments_dir = output / f"{mode}-segments"
    segments_dir.mkdir(exist_ok=True)
    for seg in segments:
        shutil.copyfile(work / seg, segments_dir / seg)

    result = {
        "key": key, "digest": digest(target), "path": str(target.relative_to(project["root"])).replace("\\", "/"),
        "segmentsDir": str(segments_dir.relative_to(project["root"])).replace("\\", "/"),
        "cover": str(cover_target.relative_to(project["root"])).replace("\\", "/"),
        "totalDurationSeconds": expected_total, "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "width": width, "height": height, "verified": True,
    }
    project["state"]["outputs"][mode] = result
    project["save"]()
    write_json(output / "delivery-report.json", {
        "output": result, "mode": mode, "generatedVideo": mode == "final", "sceneCount": len(timeline["scenes"]),
        "requests": [{k: r.get(k) for k in ("kind", "scene", "status", "usage")} for r in project["state"]["requests"]],
        "cost": "Currency cost is unknown; use provider billing. Request limits are not a currency budget.",
    })
    shutil.rmtree(work, ignore_errors=True)
    return result
