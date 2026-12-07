# Production commands

Contents: setup; story and reviews; media import and narration; preview; animation and delivery; edits; recovery.

Run commands with Python 3.10+; media processing requires FFmpeg and FFprobe with the ASS subtitle filter. Prefix scripts with their installed absolute path when outside the Skill directory. The project is separate from the installed Skill.

## Setup and preference reuse

```bash
python scripts/workflow.py init /path/to/story --title "Benny and the Apple" --route byteplus-ark
python scripts/workflow.py doctor /path/to/story
```

Use manual-seedance for manual generation, byteplus-ark for the configured API route, or local-motion-book for explicitly accepted illustrated output. There is no implicit paid default.

Write a partial settings JSON file when changing preferences, for example:

```json
{"voice":{"engine":"say","name":"Samantha","rate":135},"outputRatio":"9:16","pauseSeconds":0.7}
```

Verify the chosen macOS voice exists with `say -v '?'`; system voices are a convenient local option and may not match a professional narration service. Do not automatically download voices.

```bash
python scripts/workflow.py preferences /path/to/story --from /path/to/settings.json --save-to /path/to/my-picturebook-preferences.json
python scripts/workflow.py init /path/to/next-story --title "The Lost Star" --preferences /path/to/my-picturebook-preferences.json
```

To reuse an entire series setup (preferences, illustration style, character bible and approved anchor):

```bash
python scripts/workflow.py init /path/to/next-story --title "The Lost Star" --reuse /path/to/previous-story
```

This does not carry over story approval, spending authorization or scene media. A previously approved anchor can be reused without another generation request.

The theme and story remain project-specific. Reuse a character bible and import a known role anchor when the user wants the same series character. Keep that character definition synchronized with the imported anchor.

## Story and reviews

The agent writes original storyboard content, rather than calling an assumed text-generation API.

```bash
python scripts/workflow.py validate /path/to/story
python scripts/workflow.py approve /path/to/story --stage story
```

Record story, anchor, preview and pilot approval only after actual review or explicit user delegation covering that creative decision. An approval is not a spending grant. Existing authorization and preferences persist; do not ask repeatedly for the same thing.

## Media import and narration

Register external assets after they are generated/downloaded. Accept input paths with spaces. Images become PNG, audio becomes WAV, and imported clips are normalized to silent H.264 MP4. Generated clips may contain audio, but the renderer always maps only the separately approved narration.

```bash
python scripts/workflow.py register /path/to/story --kind anchor --file /path/to/anchor.png
python scripts/workflow.py approve /path/to/story --stage anchor
python scripts/workflow.py register /path/to/story --kind image --scene 01 --file /path/to/scene01.png
python scripts/workflow.py register /path/to/story --kind audio --scene 01 --file /path/to/line01.mp3
python scripts/workflow.py register /path/to/story --kind clip --scene 01 --file /path/to/scene01.mp4
python scripts/workflow.py register /path/to/story --kind music --file /path/to/licensed-music.mp3
```

Repeat scene imports as needed. Register the anchor before images and images before clips. Select voice.engine=say to generate local per-scene narration, otherwise import audio from an available voice tool or recording:

```bash
python scripts/workflow.py narrate /path/to/story
```

External connector invocation remains the agent's responsibility; the CLI does not invent one. A longer English line or slower voice changes the actual shot length; narration is never cut to fit the estimated duration.

## Preview

```bash
python scripts/workflow.py preview /path/to/story
python scripts/workflow.py approve /path/to/story --stage preview
```

Preview is a 540 px-wide still-image MP4 with real voice and bilingual subtitles. Artwork is fit without cropping; the lower area holds captions. Final output is 1080 px wide at the selected ratio. English and Chinese SRT files and an editable scene manifest accompany each video. Timing uses measured voice plus pause, rounded up to whole frames. A short animation source holds its last frame to preserve narration.

Listen and inspect representative frames for character consistency, pronunciation, line wrapping and Chinese glyph coverage. The doctor checks that the ASS filter exists; it cannot prove a particular font contains every glyph.

## Animation and delivery

Read byteplus-ark.md for bounded authorization. Produce one first-scene pilot, review it, then resume the remaining scenes.

```bash
python scripts/workflow.py videos /path/to/story --scene 01
python scripts/workflow.py poll /path/to/story
python scripts/workflow.py approve /path/to/story --stage pilot
python scripts/workflow.py run /path/to/story --until final --watch --max-wait 50
```

Repeat run while known tasks remain. It advances ready stages, polls/downloads existing jobs and fills a bounded queue. It stops at missing decisions, credentials, assets or exhausted authorization. No always-running background daemon is installed. Image generation is sequential; video tasks are bounded by video.maxConcurrent (default two).

```bash
python scripts/workflow.py render /path/to/story
# Only for explicitly accepted illustrated output:
python scripts/workflow.py render /path/to/story --motion-book
```

Final animation requires all current clips. Motion-book is a separate illustrated route with a slow image zoom. With brief.route=local-motion-book, run --until final produces that illustrated output after preview approval. Optional music is mixed quietly with a limiter. Each output is probed for audio/video and total duration; delivery-report.json contains request statuses and returned usage, with monetary cost left unknown unless verified externally.

## Local changes

Edit only the user's selected storyboard scene or preference field, validate and inspect status. Prompt changes automatically stale dependent assets. Preserve existing file versions until replacements succeed. To request a new variant without changing a prompt:

```bash
python scripts/workflow.py invalidate /path/to/story --kind clip --scene 03
python scripts/workflow.py status /path/to/story
```

English changes require new narration and subtitles; images remain reusable. Image-prompt changes require that scene's image and clip. A changed voice requires new narration and a new preview; clips need replacing only when their requested duration changes. Caption-only changes require re-rendering, not paid image/video generation.

## Recovery

Use poll to retry a failed download. Do not resubmit a successful job. If POST returns no usable response, inspect the provider console, then reconcile its ledger record:

```bash
python scripts/workflow.py reconcile /path/to/story --request RECORD_ID --task PROVIDER_TASK_ID
# For an uncertain image request, use the verified HTTPS output URL:
python scripts/workflow.py reconcile /path/to/story --request RECORD_ID --url VERIFIED_OUTPUT_URL
# Only after verifying no task was created:
python scripts/workflow.py reconcile /path/to/story --request RECORD_ID --verified-not-created
```

The single-process .workflow.lock prevents overlapping mutations. A crash may leave it behind: verify the recorded process has ended before removing that lock. Never delete it merely because a request is slow.

For old projects, keep old byteplus-ark-state.json and media. Register existing approved assets once, and reconcile known unfinished task IDs into the new ledger if needed; do not regenerate merely because the new ledger starts empty.
