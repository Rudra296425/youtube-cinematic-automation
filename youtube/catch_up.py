"""On-demand release of only due queue entries, oldest first."""
from argparse import ArgumentParser, Namespace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import fcntl
import json
import re
import time

from googleapiclient.errors import HttpError

import uploader
import settings
from schedule_queue import CHANNEL, LIMIT_FILE

RUNS = Path(__file__).resolve().parent.parent / 'runs'
IST = timezone(timedelta(hours=5, minutes=30))


def load_entries(root=RUNS):
    result = []
    ids = set()
    for queue in sorted(root.glob('week-*/queue.json')):
        for entry in json.loads(queue.read_text()):
            entry = dict(entry)
            entry['when'] = datetime.fromisoformat(entry['publish_at'].replace('Z','+00:00'))
            if entry['when'].tzinfo is None:
                raise RuntimeError(f'Queue date has no time zone: {queue}')
            key = (queue.parent.name, entry['id'])
            if key in ids:
                raise RuntimeError(f'Duplicate queue ID: {key}')
            ids.add(key)
            entry['queue_id'] = '/'.join(key)
            result.append(entry)
    return sorted(result, key=lambda x: (x['when'], x['queue_id']))


def title_for(e):
    return e['title'] + ('' if e['category'] == uploader.MYTHOLOGY_PLAYLIST else ' #Shorts')


def title_key(s):
    return re.sub(r'\s+#shorts\s*$', '', s.strip(), flags=re.I).casefold()


def history(yt):
    channel = yt.channels().list(part='contentDetails', id=CHANNEL).execute()['items'][0]
    playlist = channel['contentDetails']['relatedPlaylists']['uploads']
    ids = [i['snippet']['resourceId']['videoId'] for i in uploader.all_items(yt.playlistItems(), part='snippet', playlistId=playlist)]
    rows = []
    for start in range(0,len(ids),50):
        rows.extend(yt.videos().list(part='snippet,status,contentDetails', id=','.join(ids[start:start+50])).execute().get('items',[]))
    return [x for x in rows if x['snippet']['channelId'] == CHANNEL]


def fetch(yt, vid):
    items = yt.videos().list(part='snippet,status,contentDetails', id=vid).execute().get('items',[])
    return items[0] if len(items) == 1 and items[0]['snippet']['channelId'] == CHANNEL else None


def description_for(e):
    if e['category'] == uploader.MYTHOLOGY_PLAYLIST:
        return e['description']
    tags = ' '.join('#'+x.lstrip('#') for x in e['hashtags'][:4])
    return (f"{e['script']}\n\nSource: {e['source']}\n"
            f"Original cinematic illustrations for {settings.BRAND}. AI-assisted visual animation and narration.\n\n{tags}")


def guard_upload_limit():
    if LIMIT_FILE.exists():
        until = datetime.fromisoformat(json.loads(LIMIT_FILE.read_text())['retry_after'])
        if datetime.now(timezone.utc) < until:
            raise RuntimeError('YouTube upload limit still in cooldown until ' + until.astimezone(IST).isoformat())


def wait_processed(yt, vid):
    for attempt in range(160):
        item = fetch(yt, vid)
        status = item['status'] if item else {}
        if status.get('uploadStatus') == 'processed':
            return item
        if not item or status.get('uploadStatus') in ('failed','rejected','deleted'):
            raise RuntimeError(f'Video {vid} failed processing; never publish it.')
        time.sleep(15)
    raise RuntimeError(f'Video {vid} processing is pending; leave it private.')


def catch_up(entries, cutoff):
    due = [x for x in entries if x['when'] <= cutoff]
    future = len(entries) - len(due)
    print(f'Cutoff: {cutoff.astimezone(IST).isoformat()} | due {len(due)} | future untouched {future}', flush=True)
    if not due:
        return
    settings.require_channel()
    yt = uploader.service()
    uploader.confirm_channel(yt, CHANNEL)
    uploaded = history(yt)
    released, skipped = 0, 0
    for e in due:
        file = Path(e['video_file']).resolve(strict=True)
        if e['category'] not in uploader.ALL_PLAYLISTS:
            raise RuntimeError('Unknown playlist.')
        key = f'{CHANNEL}:{uploader.file_hash(file)}'
        ledger=json.loads(uploader.LEDGER.read_text()) if uploader.LEDGER.exists() else {}
        recorded = ledger.get(key)
        if key in ledger and not recorded:
            raise RuntimeError(f"Uncertain prior upload for {e['queue_id']}; inspect YouTube Studio before continuing.")
        item = fetch(yt, recorded) if recorded else None
        if recorded and not item:
            raise RuntimeError(f"Recorded upload {recorded} is missing or not owned; do not re-upload automatically.")
        if not recorded:
            matches = [v for v in uploaded if title_key(v['snippet']['title']) == title_key(title_for(e))]
            if matches:
                # An upload performed outside this tool has no trusted local file hash.
                # A matching title is enough to prevent a duplicate, but not enough to edit it.
                print(f"Possible manual upload already exists for {e['queue_id']}: {[v['id'] for v in matches]}. Skipping; inspect Studio if needed.", flush=True)
                skipped += 1
                continue
        status = item['status'] if item else {}
        if status.get('privacyStatus') == 'public':
            print(f"Already public: {e['queue_id']} | https://www.youtube.com/watch?v={recorded}", flush=True)
            skipped += 1
            continue
        if status.get('publishAt'):
            # Honor already-native-scheduled or delayed videos, never override their schedule.
            print(f"Already scheduled: {e['queue_id']} | {status['publishAt']} | https://www.youtube.com/watch?v={recorded}", flush=True)
            skipped += 1
            continue
        if item and status.get('privacyStatus') != 'private':
            raise RuntimeError(f"Unexpected visibility for {recorded}; no automatic change.")
        if not recorded:
            guard_upload_limit()
        try:
            vid = uploader.upload(yt, Namespace(channel_id=CHANNEL, file=str(file), title=title_for(e),
                      description=description_for(e), playlist=e['category'], made_for_kids=bool(e['made_for_kids']),
                      synthetic_media=bool(e['synthetic_media']), language='hi' if e['category']==uploader.MYTHOLOGY_PLAYLIST else 'en'))
        except HttpError as error:
            if any(isinstance(d,dict) and d.get('reason')=='uploadLimitExceeded' for d in (getattr(error,'error_details',[]) or [])):
                until=datetime.now(timezone.utc)+timedelta(hours=24)
                uploader.private_write(LIMIT_FILE,json.dumps({'reason':'uploadLimitExceeded','retry_after':until.isoformat()},indent=2))
                print(f'YouTube upload limit: retry no earlier than {until.astimezone(IST).isoformat()}. Remaining drafts untouched.',flush=True)
            raise
        item = wait_processed(yt, vid)
        if item['status'].get('publishAt'):
            print(f"Native schedule exists for {vid}; leave unchanged.",flush=True)
            skipped += 1
            continue
        if e.get('thumbnail'):
            uploader.set_thumbnail(yt, Namespace(channel_id=CHANNEL,video_id=vid,file=e['thumbnail']))
        uploader.publish(yt, Namespace(channel_id=CHANNEL,video_id=vid,confirm_public=True))
        item = fetch(yt, vid)
        if not item or item['status'].get('privacyStatus') != 'public':
            raise RuntimeError('YouTube did not confirm public visibility.')
        uploaded.append(item)
        released += 1
        print(f"CONFIRMED PUBLIC {e['queue_id']} | intended {e['publish_at']} | https://www.youtube.com/watch?v={vid}",flush=True)
    print(f'Complete: {released} newly confirmed public; {skipped} skipped/already present; {future} future untouched.',flush=True)


if __name__ == '__main__':
    parser=ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--confirm-due-publication',action='store_true')
    mode.add_argument('--dry-run',action='store_true')
    parser.add_argument('--as-of',help='Simulation time only; requires --dry-run and a time zone offset.')
    args=parser.parse_args()
    if args.as_of and not args.dry_run:
        parser.error('--as-of is for local dry-run only; actual uploads use current time.')
    cutoff = datetime.fromisoformat(args.as_of.replace('Z','+00:00')) if args.as_of else datetime.now(timezone.utc)
    if cutoff.tzinfo is None: parser.error('Simulation time requires explicit time zone.')
    entries=load_entries()
    if not entries: raise SystemExit('No completed local queues exist.')
    if args.dry_run:
        due=[e for e in entries if e['when']<=cutoff]
        print(f'Local dry run as of {cutoff.astimezone(IST).isoformat()}: {len(due)} due; {len(entries)-len(due)} future.')
        for e in due: print(e['publish_at'], e['category'], e['title'])
        raise SystemExit(0)
    with (Path(__file__).resolve().parent/'.catch-up.lock').open('a') as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise SystemExit('Another catch-up upload is already running.')
        catch_up(entries,cutoff)
