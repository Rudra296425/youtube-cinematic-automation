---
name: youtube-cinematic-automation
description: Research video topics, storyboard and render original cinematic YouTube Shorts or long-form bilingual stories, prepare weekly content queues, analyze audience performance, and publish approved due videos through the YouTube API. Use for creating, scheduling, or operating a personal YouTube video pipeline.
---

# YouTube cinematic automation

Use the repository root as the working directory. For first-time setup follow `README.md`; do not request or print secrets in chat. Use local Python and the renderer scripts, original user-approved illustrations, and the authorized channel only.

1. Check the user's channel and analytics when available; research timely or evergreen topics against trustworthy primary sources. Do not promise virality. Distinguish sacred or fictional narrative from factual claims.
2. Write an original script, split it into visually distinct narration beats, and generate suitable original artwork with an available image-generation tool. For Shorts use the manifest schema in `examples/shorts.json`; for long-form use `examples/story.json` and expand it with substantial original chapters and accurate English translations. Store images under the specified local folder. The renderer provides cinematic motion of illustrations, not generated live-action footage.
3. Render, verify audio/video duration, inspect representative frames, check legible timed subtitles, source accuracy, and metadata. Maintain `runs/week-YYYY-MM-DD/queue.json` containing only reviewed, finished videos, with timezone-aware intended release times and absolute local paths. Use `examples/queue.json` as the schema.
4. If the user explicitly requests upload and public release, check the selected channel and run `youtube/catch_up.py --confirm-due-publication` for overdue entries only; `--dry-run` previews the queue. Alternatively use `youtube/schedule_queue.py --results <queue.json> --confirm-schedule` for explicitly requested future native scheduling. Preserve existing schedules, never duplicate an uncertain upload, and verify public or scheduled state. Stop when the provider imposes a limit; retain drafts and wait for reset. Never bypass platform restrictions.
5. Report actual outcomes and next steps. Keep paid services opt-in, credentials and generated assets local, and disclose AI use honestly. Do not upload automatically when the user asks only for generation or advice.
