# Project data contract

`brief.json` holds the brief and route. `storyboard.json` holds approved creative content. `preferences.json` holds rendering/voice/provider choices. `workflow-state.json` schemaVersion 2 is the single execution ledger.

## Storyboard

Accept schemaVersion 1 for compatibility; create version 2 for new stories. Require title, profile, stylePrefix, visualBible.anchorDescription and 1–24 scenes. If sceneCount is present, it must match the scene array length. IDs must be unique and use only letters, digits, underscores and hyphens.

Each scene requires id, title, english, chinese, durationSeconds (2–30 estimate), imagePrompt and motionPrompt. focusWords and legacy keywords are optional. Story-level learningGoal and focusWords may explain the educational aim. Keep explicit duration strings out of new motion prompts; the adapter supplies the real requested duration.

```json
{
  "schemaVersion": 2,
  "title": "Benny Shares an Apple",
  "profile": "vertical-short",
  "sceneCount": 6,
  "learningGoal": "Can I share it with you?",
  "focusWords": ["share", "friend", "happy"],
  "stylePrefix": "Warm wax-crayon picture-book illustration, no text.",
  "visualBible": {"anchorDescription": "Small brown rabbit, long ears, blue scarf.", "mustKeep": ["blue scarf", "brown fur"]},
  "scenes": [{"id":"01", "title":"An apple", "english":"Benny found a red apple.", "chinese":"本尼找到了一颗红苹果。", "durationSeconds":5, "imagePrompt":"Keep the anchor. Benny finds an apple in a meadow.", "motionPrompt":"Benny leans closer. Grass moves gently. Stable camera, preserve exact character design."}]
}
```

The illustration above shows one scene for field reference; a six-scene story must contain all six entries.

## Preferences

Default artwork 3:4, delivery 9:16, pauseSeconds 0.6, minSceneSeconds 3, voice engine import, English 48 px and Chinese 36 px at a 1080 px delivery width. Existing preferences are merged with defaults. Explicit model environment overrides remain supported.

Voice engines: import (per-scene external narration) or say (local macOS system voice). No cloud TTS key or endpoint is assumed. `voice.name` and `voice.rate` participate in narration invalidation.

Use a user-selected preferences file to reuse settings between projects. Do not store secrets in it. The route belongs to brief.json, not the reusable voice/style settings. Reusable role anchors are imported separately as media; do not silently upload them.

## Execution ledger and dependencies

- Store assets under keys anchor:main, image:<id>, audio:<id>, clip:<id>.
- Each record contains a relative path, content digest, input fingerprint and creation time. Never treat existence alone as validity.
- Anchor depends on style, character bible, artwork ratio and image settings.
- Image depends on its scene prompt, style, artwork ratio, image settings and current anchor digest.
- Narration depends on its English line and voice settings.
- Clip depends on its motion prompt, image digest, rounded requested duration and video settings. Duration depends on actual current narration; without narration, use the estimate for planning only.
- Preview/final depend on story, preferences and current media; rendered output digests protect reuse of externally edited output files.
- Approval tokens identify exact reviewed content. Grants scope authorization to the story and provider settings, expire after 24 hours, and bound all attempts, task counts and video seconds.
- Journal a submission before POST. Keep unknown/submitting tasks blocked until reconciliation. Never automatically repeat an ambiguous POST.
- Download to a temporary file, probe it, then move into place and record it. A failed download keeps the existing provider job recoverable.

Version 1 stub workflow-state files are upgraded in memory. Existing assets remain on disk and must be registered once; old byteplus-ark-state.json is retained for manual task recovery, not silently converted into approvals or new generation requests.

## Delivery

`outputs/preview.mp4`, `final.mp4` or `motion-book.mp4` plus corresponding `.en.srt`, `.zh.srt`, `.bilingual.srt`, `.timeline.json`, and delivery-report.json. Timeline JSON is an editable scene/media manifest; it is not a native editor project. Preserve project media for revisions.
