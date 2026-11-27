"""Render dialogue-timed vertical illustrated Shorts with the local cinematic engine."""
from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
from pathlib import Path
import re
import textwrap

from mythology import render_story as video

ROOT = Path(__file__).resolve().parent
CATEGORIES = {"Amazing Facts", "Unsolved Mysteries", "Space & Science", "Strange History", "Technology & AI", "Animal Facts", "Psychology"}
video.WIDTH, video.HEIGHT = 720, 1280
video.VOICE = "en-US-GuyNeural"
# Leave room for Shorts interface, especially the bottom description and right controls.
SUBS = ("subtitles=captions.srt:force_style='FontName=Arial,FontSize=12,"
        "PrimaryColour=&H00FFFFFF,OutlineColour=&H90000000,BorderStyle=3,Outline=1,Shadow=0,"
        "Alignment=2,MarginV=43,MarginL=18,MarginR=36'")

def short_cues(narration, bounds, duration):
    """Compact captions: one or two brief lines at a time in mobile-safe space."""
    cues = []
    for i, (beat, (start, end)) in enumerate(zip(narration, bounds)):
        end = min(duration, end + 0.16, bounds[i+1][0] - 0.03 if i+1 < len(bounds) else duration)
        lines = textwrap.wrap(beat, width=25, break_long_words=False, break_on_hyphens=False)
        chunks = ['\n'.join(lines[j:j+2]) for j in range(0, len(lines), 2)]
        weights = [max(1,len(t.split())) for t in chunks]
        span = end-start
        cursor = start
        for chunk, weight in zip(chunks, weights):
            finish=cursor + span*weight/sum(weights)
            cues.append((cursor, finish, chunk))
            cursor=finish
    return cues


async def render(manifest: Path, out: Path, only: str | None = None):
    items = json.loads(manifest.read_text())
    if not items or any(i['category'] not in CATEGORIES for i in items):
        raise ValueError('Every Short must use a supported category.')
    ids = [i.get('id', re.sub(r'[^a-z0-9]+', '-', i['category'].lower()).strip('-')) for i in items]
    if len(set(ids)) != len(ids) or any(not re.fullmatch(r'[a-z0-9-]+', i) for i in ids):
        raise ValueError('Every Short needs a distinct safe ID.')
    if only is not None and only not in ids:
        raise ValueError('Unknown Short ID.')
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for item, slug in zip(items, ids):
        folder = out / slug
        if only is not None and slug != only:
            if (folder/'result.json').exists():
                result=json.loads((folder/'result.json').read_text())
                if Path(result['video_file']).is_file(): results.append(result)
            continue
        folder.mkdir(exist_ok=True)
        result_file = folder / 'result.json'
        if result_file.exists():
            result = json.loads(result_file.read_text())
            if Path(result['video_file']).is_file():
                results.append(result)
                continue
        scenes = item['scenes']
        if not 5 <= len(scenes) <= 12:
            raise ValueError('Each Short needs 5–12 independently illustrated narrative beats.')
        narration = [s['narration'].strip() for s in scenes]
        if ' '.join(narration).split() != item['script'].split():
            raise ValueError('Scene narration must match the complete script exactly.')
        photos = [s['file'] for s in scenes]
        if len(set(photos)) != len(photos):
            raise ValueError('Use a distinct illustration for each scene.')
        images = manifest.parent / 'images' / slug
        chapter = {'segments': [[n, n] for n in narration], 'cinematic_shots': [
            [{k: v for k, v in s.items() if k != 'narration'}] for s in scenes
        ]}
        print(f'Rendering {item["category"]}: {item["title"]}', flush=True)
        events = await video.narrate(chapter, folder)
        duration = video.audio_duration(folder / 'narration.wav')
        if not 20 <= duration <= 45:
            raise RuntimeError(f'Actual narration is {duration:.1f}s; revise the script to fit 20–45 seconds.')
        bounds = video.align_segments(chapter['segments'], events, duration)
        timeline = video.cinematic_timeline(chapter, bounds, duration, images)
        if len(timeline) != len(scenes):
            raise RuntimeError('A beat exceeds eight seconds; split it into a new illustrated scene.')
        video.write_srt(folder / 'captions.srt', short_cues(narration, bounds, duration))
        clips = []
        for j, shot in enumerate(timeline):
            clip = folder / f'shot-{j:02}.mp4'
            video.render_cinematic_shot(shot, clip, folder)
            clips.append(clip)
        (folder / 'concat.txt').write_text('\n'.join(f"file '{p.name}'" for p in clips) + '\n')
        video.ffmpeg(['-f','concat','-safe','0','-i','concat.txt','-i','narration.wav','-filter_threads','2','-vf',SUBS,
                      *video.VIDEO_CODEC,*video.AUDIO_CODEC,'-t',f'{duration:.4f}','-shortest','-movflags','+faststart','final.mp4'], folder)
        actual = video.probe_duration(folder / 'final.mp4')
        if not 19.8 <= actual <= 45.2:
            raise RuntimeError(f'Unexpected final duration: {actual:.2f} seconds')
        result = {**item, 'video_file': str(folder / 'final.mp4'), 'made_for_kids': False,
                  'synthetic_media': bool(item.get('synthetic_media', True)), 'visuals': 'original AI-assisted cinematic illustrations',
                  'duration_seconds': actual, 'shot_count': len(timeline)}
        result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        results.append(result)
        print(f'Ready: {actual:.1f}s, {len(timeline)} distinct moving shots', flush=True)
    (out / 'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--only', help='Render one known manifest entry, preserving prior results.')
    args = parser.parse_args()
    with (ROOT / '.render.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('Another video render is running; defer this batch.')
        asyncio.run(render(args.manifest.resolve(), args.out.resolve(), args.only))
