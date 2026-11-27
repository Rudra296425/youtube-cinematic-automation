# YouTube Cinematic Automation

An agent-assisted, end-to-end workflow for researching, creating, reviewing, and publishing original cinematic YouTube videos. Built for creators who want a repeatable local pipeline rather than uploading generic stock-footage videos.

## What it does

- Research and editorial planning through your AI agent, with source attribution.
- Original illustrated vertical Shorts and Hindi long-form stories with English captions.
- Local FFmpeg camera animation, scene cuts timed to narration, and optional parallax.
- YouTube OAuth connection, playlists, thumbnails, upload verification and deduplication.
- Weekly local queues, on-demand catch-up publishing and native future scheduling.
- Basic and advanced YouTube Analytics reports.

The included renderer animates original still illustrations; it is not a text-to-video model. Image generation and topic research require an agent with suitable tools or manually supplied assets. Edge TTS requires network access. No paid image/video API is integrated by default. YouTube approval, quota, and account limits still apply; earnings and views are not guaranteed.

## Quick start (macOS)

Prerequisites: Python 3.11+ or [uv](https://docs.astral.sh/uv/), Git, a Google account with a YouTube channel, and a Mac with sufficient free disk space. On a Mac with an older system Python, install uv or a recent Python (for example `brew install python@3.11`; then run `PYTHON_BIN=python3.11 bash setup.sh`). The renderer uses macOS Arial fonts and FFmpeg bundled through imageio-ffmpeg; other operating systems have not been tested.

```sh
git clone https://github.com/Rudra296425/youtube-cinematic-automation.git
cd youtube-cinematic-automation
bash setup.sh
source .venv/bin/activate
```

### Connect YouTube (one-time guided setup)

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and enable YouTube Data API v3. Optionally enable YouTube Analytics API.
2. Configure Google Auth Platform branding/audience. For a testing app, add your own Google account as a test user. Create a Desktop app OAuth client; download its JSON as `youtube/client_secrets.json` (never commit this file).
3. Run `python youtube/uploader.py connect`. Open the printed OAuth URL, select the intended YouTube channel and grant the requested permissions. The program prints the authenticated channel ID. Copy that ID and your brand name into `config.json`.
4. Create the category playlists using the verified ID from step 3:

```sh
python youtube/uploader.py ensure-playlists --channel-id YOUR_CHANNEL_ID
python youtube/uploader.py ensure-mythology-playlist --channel-id YOUR_CHANNEL_ID
```

Google may require OAuth verification, test-user reauthorization, or YouTube API project audit depending on use. Use official policies and never bypass restrictions. See [YouTube API upload docs](https://developers.google.com/youtube/v3/docs/videos/insert) and [OAuth desktop apps](https://developers.google.com/identity/protocols/oauth2/native-app).

### Use with an AI coding agent

Open this repository in your agent and prompt: **Use the skill in `skills/youtube-cinematic-automation/SKILL.md` to guide setup, research a week of topics, and prepare a local content queue. Do not publish until I say start upload.** The skill is portable guidance; the agent must have its own image-generation/research capabilities. No credentials should be pasted into a chat.

### Render a Short

Copy `examples/shorts.json` into `runs/week-YYYY-MM-DD/manifest.json`, choose actual dates and sources, and generate distinct original images under `runs/week-YYYY-MM-DD/images/<id>/`. Each narration beat should fit within eight seconds. The combined script must match the scenes verbatim.

```sh
python studio/cinematic_shorts.py --manifest runs/week-YYYY-MM-DD/manifest.json --out runs/week-YYYY-MM-DD/shorts
```

### Render a long-form story

Use `examples/story.json` as a schema, expand to 10 or more meaningful chapters and enough Hindi narration for 10+ minutes, and add original landscape artwork under the story's adjacent `images/` directory. Set a title image for the opening disclaimer. Each chapter contains bilingual segments and matching lists of moving shots. The example is intentionally abbreviated; it is not a complete film.

```sh
python studio/mythology/render_story.py --story runs/week-YYYY-MM-DD/mythology/episode/story.json --out runs/week-YYYY-MM-DD/mythology/episode/render
```

Inspect audio, video, subtitles, factual claims and metadata before adding finished entries to `runs/week-YYYY-MM-DD/queue.json`. See the queue schema in `examples/queue.json`. Use absolute video paths and timezone-aware intended dates. An agent can assemble the queue from the renderer's result JSON files; the reviewed queue is the publishing input.

For already-reviewed Short results and long-form queue entries, assemble them and export a calendar without uploading:

```sh
python studio/build_queue.py --shorts runs/week-YYYY-MM-DD/shorts/results.json --long-entries reviewed-long-entries.json --out runs/week-YYYY-MM-DD/queue.json
```

Omit `--long-entries` for Shorts-only batches. Long-form entries require the same scheduling/review fields as the Short queue plus a `description` (with sources), category `Hindu Mythology`, and optional `thumbnail`.

### Publishing

```sh
python youtube/catch_up.py --dry-run
# Only after review and explicit approval to publish due videos:
python youtube/catch_up.py --confirm-due-publication
```

Catch-up selects only entries whose intended timestamp is at or before the current time, oldest first. It verifies ownership, skips previous uploads, respects limits and retains future entries. For a different timezone, use explicit offsets in each entry. The default report display uses IST.

To upload a reviewed future batch privately and schedule it natively, explicitly use:

```sh
python youtube/schedule_queue.py --results runs/week-YYYY-MM-DD/queue.json --confirm-schedule
```

Once YouTube confirms native scheduling, the local machine need not be online for publication. A local catch-up command, in contrast, requires the machine and network to be available. Use YouTube Studio to confirm visibility and schedules.

### Analytics

```sh
python youtube/analytics.py --connect-advanced
python youtube/analytics.py
```

The advanced step grants a separate read-only scope. Reports can lag. Do not infer a winning category from tiny samples or treat raw views as qualifying monetization views.

Run the offline queue tests with `python -m unittest discover -s tests`. No OAuth tokens or live uploads are required for these tests.

## Editorial quality and privacy

Use original artwork, scripts and narration; verify claims, licenses and AI disclosures. Avoid repetitive mass-produced uploads, misleading clickbait, subscriber exchanges, and buying views. Respect the [YouTube monetization policies](https://support.google.com/youtube/answer/1311392). The repository excludes credential files, ledger state, analytics, generated videos, and local channel config by design.

## Credits

The original local workflow was developed around [MoneyPrinterTurbo](https://github.com/harry0703/MoneyPrinterTurbo), an MIT-licensed project by Harry. This standalone cinematic renderer, queue, uploader and agent workflow are separate orchestration code and do not vendor MoneyPrinterTurbo. Runtime libraries are credited in `requirements.txt`; see their respective licenses. This is an independent project, not affiliated with YouTube or Google.
