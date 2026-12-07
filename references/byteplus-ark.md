# BytePlus Ark/LAS production route

Use the user's configured Ark image and LAS video credentials. Default model IDs remain those used by the original repository; availability and account access must be verified in the provider console.

## Prerequisites

- Python 3.10+, FFmpeg/FFprobe with ASS subtitles.
- ARK_API_KEY for images and LAS_API_KEY for animation in ignored local .env or environment variables. Do not assume these credentials are interchangeable.
- Approved original storyboard, narration source and explicit authorization for paid submissions.

Copy assets/provider.env.example from the installed Skill into the project's .env and edit it locally. Then run:

```bash
python scripts/workflow.py doctor /path/to/story
python scripts/workflow.py plan /path/to/story
```

Doctor makes no provider requests or remote key checks. Plan spends no credits. Before narration exists, video durations are estimates.

## Batch authorization

Only after the user approves the displayed scope, record a bounded grant. Example for seven image requests, six video requests and 36 requested video seconds:

```bash
python scripts/workflow.py authorize /path/to/story --images 7 --videos 6 --seconds 36 --attempts 2 --confirm
```

Use limits matching the actual plan and authorization, not this example blindly. Grants expire in 24 hours; they include retries and do not reset on resume. Per-input attempts are also capped. These are task/second limits, not a currency ceiling. Enforcing a currency ceiling requires a separately verified price model; never invent a price.

## Production

```bash
python scripts/workflow.py approve /path/to/story --stage story
python scripts/workflow.py anchor /path/to/story
# Review the actual anchor:
python scripts/workflow.py approve /path/to/story --stage anchor
python scripts/workflow.py run /path/to/story --until preview
# Import or generate any missing narration, then run again.
# Review and listen to preview.mp4:
python scripts/workflow.py approve /path/to/story --stage preview
python scripts/workflow.py run /path/to/story --until final --watch --max-wait 50
# Review the actual first-scene pilot:
python scripts/workflow.py approve /path/to/story --stage pilot
python scripts/workflow.py run /path/to/story --until final --watch --max-wait 50
```

Continue run calls while known tasks remain. Images are sequential. Videos use at most video.maxConcurrent outstanding tasks (default two); first-scene pilot review precedes the remaining scenes. One current user-authorized grant covers multiple submissions without repeated per-scene spending questions.

## API behavior

- Ark: POST /images/generations, configured model and size preset, artwork ratio in the prompt, style prefix in anchor and scene prompts. Attach approved local PNG bytes as a data URL for consistency.
- LAS: POST /contents/generations/tasks, scene PNG as first_frame, ratio adaptive, explicit rounded duration and resolution, generate_audio=false. Use the separate approved narration in the final video.
- Local reference bytes avoid dependence on expiring provider URLs. They are transferred only to the configured provider, without publishing them to an unrelated host.
- Journal before POST; save task IDs before polling and output URLs before downloading. Probe downloads before registration. A failed download is recoverable without a new generation request.
- Adapter duration bounds: 4–15 seconds for the default 2.0 family, up to 30 for 2.5. Other families need deliberate adapter support.
- POST timeout/ambiguous failure becomes unknown and blocks replacement until reconciliation. Explicit 4xx rejection becomes failed. Resume safe queries/downloads separately.

Official references checked for this update:

- https://docs.byteplus.com/en/docs/modelark/image-generation-api
- https://docs.byteplus.com/en/docs/Byteplus_LAS/video_gen_enhanced

Local and simulated-provider tests do not certify a user's real model access, quota or billing.

## Compatibility

All provider work runs through `workflow.py`. The `videos` command submits clips, `poll` refreshes task status, and `authorize --confirm` records a bounded grant. Approve and authorize explicitly. See production-workflow.md for asset registration and uncertain-task reconciliation.
