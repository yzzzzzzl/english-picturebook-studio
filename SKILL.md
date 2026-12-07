---
name: english-picturebook-studio
description: "Create, resume or revise original English picturebook videos from a theme: simple bilingual stories, consistent characters, narration-timed previews, bilingual subtitles and local MP4 delivery. A Python workflow with content-fingerprint asset tracking, scoped invalidation, approval gates, bounded paid-task authorization and recovery. Use for English children's illustrated videos, story animation, series production and single-scene edits."
agent_created: true
---

# English Picturebook Studio

Turn a theme into a reviewable preview, then a finished video. Keep the structured story and original assets editable. Never claim a prompt package, static preview or untested API configuration is a finished animation.

This is a self-contained Python rewrite of a production-grade picturebook workflow. The story and natural-language edits are written by the calling agent; scripts handle state, media and delivery deterministically.

## Environment and entry point

- Python 3.10+; FFmpeg and FFprobe with the `ass` subtitle filter; `edge-tts` for free English narration (`python scripts/workflow.py setup-voice`, `setup-ffmpeg`).
- All commands: `python <skill-dir>/scripts/workflow.py <command> <project> [options]`. Output is JSON on stdout.
- The project lives outside the skill directory. Never search unrelated personal folders for an existing project.

Read `references/story-and-language.md` before drafting, `references/visual-continuity.md` before generating images, and `references/production-workflow.md` for commands and recovery. `references/data-contract.md` defines the JSON files; `references/byteplus-ark.md` covers paid routes.

## Defaults (use unless the user decides otherwise)

- Age 4–8, pre-A1/A1 English, **5 short scenes**, 5–7 simple words per scene.
- Warm wax-crayon + colored-pencil style, rounded shapes, paper grain, no text inside images.
- **9:16 fullscreen**, bilingual captions in the mobile safe zone; ending word card on.
- Narration: `edge-tts`, kid-cute preset `en-US-AnaNeural`.
- Route `manual-seedance` by default (no automatic paid requests). `local-motion-book` renders an illustrated motion-book; `byteplus-ark` is the paid API route.
- Fast mode (`--fast`) delegates story/anchor/preview/pilot gates to the story approval; use it only for demos or batches and say so explicitly. For paid or final delivery, obtain real explicit approvals.
- Show one compact summary; ask only for choices that materially change the output.

## Three-turn production loop

Never demand technical flags from the user.

1. **Turn 1 — story and character anchor.** `init` the project, write `storyboard.json` (scenes + `visualBible`), `validate`, then generate the full-body anchor image. **Stop** and present story + anchor for confirmation. Do not draw scenes yet.
2. **Turn 2 — scene images.** After approval (`approve --stage story-and-anchor`), generate each 9:16 scene image with the anchor as reference and `mustKeep` repeated. **Stop** and show all images for consistency review.
3. **Turn 3 — narration and delivery.** Generate per-scene narration (`narrate`, `--until audio`), render `preview` and deliver the audio + preview for review. After confirmation, render the final video: `local-motion-book` → `render --motion-book`; real animation → authorize a bounded batch, then `videos`/`run --until final --watch`. Deliver MP4, cover, three SRT files, timeline JSON and delivery report.

## Command quick reference

```bash
python scripts/workflow.py init <project> --title "..." --route local-motion-book --fast --voice-preset kid-cute
python scripts/workflow.py batch-init <dir> --themes "A|B|C" --reuse <project> --fast
python scripts/workflow.py doctor <project>
python scripts/workflow.py validate <project>
python scripts/workflow.py status <project>
python scripts/workflow.py approve <project> --stage story-and-anchor
python scripts/workflow.py register <project> --kind anchor --file <anchor.png>
python scripts/workflow.py register <project> --kind image --scene 01 --file <scene.png>
python scripts/workflow.py register <project> --kind audio --scene 01 --file <line.wav>
python scripts/workflow.py narrate <project>
python scripts/workflow.py preview <project>
python scripts/workflow.py render <project> --motion-book
python scripts/workflow.py plan <project>
python scripts/workflow.py authorize <project> --images 6 --videos 5 --seconds 20 --confirm
python scripts/workflow.py run <project> --until final --watch --max-wait 50
python scripts/workflow.py invalidate <project> --kind audio --scene 01
python scripts/workflow.py reconcile <project> --request ID --verified-not-created
python scripts/workflow.py export-manual-seedance-package <storyboard.json>
```

## Changes and continuation

- Locate and `status` an existing project before creating another; reuse `preferences.json` and the approved anchor.
- English edits invalidate narration; image-prompt edits invalidate that scene image and its dependent clip; role/style edits invalidate affected visuals; subtitle edits only require a new render. Use `invalidate` for scoped rework, never delete the project.
- `run` is a bounded, repeatable advance command, not a background daemon. Stop at an unmet creative decision, missing source, exhausted authorization or uncertain submission, and state the exact next action.

## Honesty and safety

- Keys stay in local `.env` or environment; never in chat, prompts, manifests, logs or Git.
- `authorize` records request/second/attempt caps **after** explicit user approval. These are task caps, not a currency guarantee. Report real provider usage; never invent costs.
- Journal every submission before POST. An uncertain response is `unknown`; reconcile with the provider console before any resend. Downloads go to temp, are probed, then registered.
- Use original, licensed or public-domain stories, characters, music and assets. Avoid copying protected picturebooks or a living illustrator's signature style.
- Inspect frames and listen to narration with available tools. Structural checks cannot certify character continuity, pronunciation or font glyph coverage; disclose anything unverified.
