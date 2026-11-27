"""Upload validated, never-published videos and verify their native YouTube schedule."""
from argparse import ArgumentParser, Namespace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import time

import uploader
import settings
from googleapiclient.errors import HttpError

CHANNEL = settings.CHANNEL_ID
LIMIT_FILE = Path(__file__).resolve().parent / 'upload-limit.json'

def schedule_entries(entries):
    settings.require_channel()
    if LIMIT_FILE.exists():
        retry_at = datetime.fromisoformat(json.loads(LIMIT_FILE.read_text())['retry_after'])
        if datetime.now(timezone.utc) < retry_at:
            raise RuntimeError(f'YouTube channel upload limit blocked further uploads. Do not retry before {retry_at.isoformat()}.')
    yt = uploader.service()
    uploader.confirm_channel(yt, CHANNEL)
    for e in sorted(entries, key=lambda e: datetime.fromisoformat(e['publish_at'].replace('Z','+00:00'))):
        when = datetime.fromisoformat(e['publish_at'].replace('Z', '+00:00'))
        if when.tzinfo is None:
            raise RuntimeError('Publication schedules must be timezone-aware.')
        path = Path(e['video_file']).resolve(strict=True)
        if when <= datetime.now(timezone.utc):
            key=f'{CHANNEL}:{uploader.file_hash(path)}'
            ledger=json.loads(uploader.LEDGER.read_text()) if uploader.LEDGER.exists() else {}
            vid=ledger.get(key)
            found=yt.videos().list(part='snippet,status',id=vid).execute().get('items',[]) if vid else []
            if found and found[0]['snippet']['channelId']==CHANNEL and found[0]['status']['privacyStatus']=='public':
                print(f'Already public: {e.get("id",e["title"])} | {vid}',flush=True)
            else:
                print(f'MISSED SLOT: {e.get("id",e["title"])} | {e["publish_at"]}; not uploading or publishing late.',flush=True)
            continue
        if e['category'] not in uploader.ALL_PLAYLISTS:
            raise RuntimeError('Unknown playlist.')
        title = e['title'] + ('' if e['category'] == uploader.MYTHOLOGY_PLAYLIST else ' #Shorts')
        if e['category'] == uploader.MYTHOLOGY_PLAYLIST:
            description = e['description']
        else:
            tags = ' '.join('#'+x.lstrip('#') for x in e['hashtags'][:4])
            description = f"{e['script']}\n\nSource: {e['source']}\nOriginal cinematic illustrations for {settings.BRAND}. AI-assisted visual animation and narration.\n\n{tags}"
        try:
            vid = uploader.upload(yt, Namespace(channel_id=CHANNEL, file=str(path), title=title, description=description,
                     playlist=e['category'], made_for_kids=bool(e['made_for_kids']), synthetic_media=bool(e['synthetic_media']),
                     language='hi' if e['category'] == uploader.MYTHOLOGY_PLAYLIST else 'en'))
        except HttpError as error:
            if any(isinstance(d,dict) and d.get('reason')=='uploadLimitExceeded' for d in (getattr(error,'error_details',[]) or [])):
                retry_at=datetime.now(timezone.utc)+timedelta(hours=24)
                uploader.private_write(LIMIT_FILE,json.dumps({'reason':'uploadLimitExceeded','retry_after':retry_at.isoformat()},indent=2))
                print(f'YouTube channel upload limit. No more uploads before {retry_at.isoformat()}. Drafts retained.',flush=True)
            raise
        if e.get('thumbnail'):
            uploader.set_thumbnail(yt, Namespace(channel_id=CHANNEL, video_id=vid, file=e['thumbnail']))
        for attempt in range(160):
            items=yt.videos().list(part='status',id=vid).execute().get('items',[])
            status=items[0]['status'] if items else {}
            if status.get('uploadStatus')=='processed': break
            if status.get('uploadStatus') in ('failed','rejected','deleted') or not items:
                raise RuntimeError(f'Upload processing failed for {vid}; no public release.')
            time.sleep(15)
        else: raise RuntimeError(f'Processing still pending for {vid}; leave private.')
        uploader.schedule(yt, Namespace(channel_id=CHANNEL, video_id=vid, publish_at=e['publish_at']))
        print(f"CONFIRMED {e.get('id',title)} | {e['publish_at']} | https://www.youtube.com/watch?v={vid}",flush=True)

if __name__ == '__main__':
    p=ArgumentParser(); p.add_argument('--results',type=Path,required=True); p.add_argument('--only'); p.add_argument('--confirm-schedule',action='store_true',required=True)
    a=p.parse_args(); results=json.loads(a.results.read_text())
    if a.only: results=[e for e in results if e.get('id')==a.only]
    if not results: raise SystemExit('No selected verified entries.')
    schedule_entries(results)
