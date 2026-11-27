"""Personal YouTube uploader with channel verification and duplicate protection."""

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

ROOT = Path(__file__).resolve().parent
TOKEN = ROOT / "token.json"
CLIENT = ROOT / "client_secrets.json"
LEDGER = ROOT / "uploads.json"
SCOPES = ["https://www.googleapis.com/auth/youtube"]
CATEGORIES = (
    "Amazing Facts", "Unsolved Mysteries", "Space & Science", "Strange History",
    "Technology & AI", "Animal Facts", "Psychology",
)
MYTHOLOGY_PLAYLIST = "Hindu Mythology"
ALL_PLAYLISTS = (*CATEGORIES, MYTHOLOGY_PLAYLIST)


def private_write(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(data)
    os.replace(tmp, path)


def service(interactive=False):
    credentials = None
    if TOKEN.exists():
        credentials = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if not credentials or not credentials.valid:
        if credentials and credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        elif interactive:
            flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT), SCOPES)
            credentials = flow.run_local_server(port=0, open_browser=False, timeout_seconds=600, prompt="consent")
        else:
            raise RuntimeError("YouTube is not authorized; run connect first.")
        private_write(TOKEN, credentials.to_json())
    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def channel(yt):
    items = yt.channels().list(part="snippet", mine=True, maxResults=50).execute().get("items", [])
    if len(items) != 1:
        raise RuntimeError("Expected exactly one authorized channel. Choose the intended channel and reconnect.")
    return items[0]["id"], items[0]["snippet"]["title"]


def confirm_channel(yt, expected):
    channel_id, title = channel(yt)
    if channel_id != expected:
        raise RuntimeError("Authorized channel differs from the confirmed destination; no changes made.")
    print(f"Channel: {title} ({channel_id})", flush=True)


def all_items(resource, **kwargs):
    page_token = None
    while True:
        response = resource.list(pageToken=page_token, maxResults=50, **kwargs).execute()
        yield from response.get("items", [])
        page_token = response.get("nextPageToken")
        if not page_token:
            break


def playlists(yt):
    result = {}
    for p in all_items(yt.playlists(), part="snippet", mine=True):
        name = p["snippet"]["title"]
        if name in ALL_PLAYLISTS and name in result:
            raise RuntimeError(f"Duplicate playlist named {name}; manually choose the intended playlist.")
        result[name] = p["id"]
    return result


def ensure_playlists(yt, names=CATEGORIES):
    existing = playlists(yt)
    for name in names:
        if name not in existing:
            description = ("Respectful Hindi retellings of Hindu sacred epics and traditional stories, with English subtitles and original illustrations. Interpretive stories acknowledge their textual sources." if name == MYTHOLOGY_PLAYLIST else f"Original Shorts exploring {name.lower()}.")
            item = yt.playlists().insert(part="snippet,status", body={
                "snippet": {"title": name, "description": description},
                "status": {"privacyStatus": "public"},
            }).execute()
            existing[name] = item["id"]
            print(f"Created: {name}", flush=True)
        else:
            print(f"Already exists: {name}", flush=True)
    return existing


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def upload(yt, args):
    path = Path(args.file).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() != ".mp4" or not path.stat().st_size:
        raise RuntimeError("A non-empty MP4 is required.")
    mapping = playlists(yt)
    if args.playlist not in mapping:
        raise RuntimeError("Destination playlist does not yet exist. Run ensure-playlists first.")
    key = f"{args.channel_id}:{file_hash(path)}"
    ledger = json.loads(LEDGER.read_text()) if LEDGER.exists() else {}
    if key in ledger:
        video_id = ledger[key]
        if not video_id:
            raise RuntimeError("An earlier upload has uncertain status. Inspect YouTube Studio before retrying.")
        print(f"Reusing recorded video: {video_id}", flush=True)
    else:
        # Mark pending before attempting upload; avoid a duplicate if a previous response was lost.
        ledger[key] = None
        private_write(LEDGER, json.dumps(ledger, indent=2))
        media = MediaFileUpload(str(path), mimetype="video/mp4", resumable=True)
        snippet = {"title": args.title, "description": args.description, "categoryId": "27"}
        if getattr(args,"language",None): snippet["defaultLanguage"]=args.language
        request = yt.videos().insert(part="snippet,status", body={
            "snippet": snippet,
            "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": args.made_for_kids,
                       "containsSyntheticMedia": args.synthetic_media},
        }, media_body=media)
        response = None
        try:
            while response is None:
                _, response = request.next_chunk(num_retries=3)
        except HttpError as error:
            # A definitive provider upload-limit rejection creates no video. Keep
            # the pending guard for all uncertain transport and server failures.
            details = getattr(error, 'error_details', []) or []
            if any(isinstance(d, dict) and d.get('reason') == 'uploadLimitExceeded' for d in details):
                if ledger.get(key) is None:
                    ledger.pop(key, None)
                    private_write(LEDGER, json.dumps(ledger, indent=2))
                print('YouTube daily channel upload limit reached. Wait for the authorized limit to reset; do not retry or circumvent it.', flush=True)
            raise
        video_id = response["id"]
        ledger[key] = video_id
        private_write(LEDGER, json.dumps(ledger, indent=2))
        print(f"Uploaded privately: {video_id}", flush=True)
    playlist_id = mapping[args.playlist]
    if not any(item["snippet"]["resourceId"]["videoId"] == video_id for item in
               all_items(yt.playlistItems(), part="snippet", playlistId=playlist_id, videoId=video_id)):
        yt.playlistItems().insert(part="snippet", body={"snippet": {"playlistId": playlist_id,
            "resourceId": {"kind": "youtube#video", "videoId": video_id}}}).execute()
    print(f"Added to {args.playlist}: https://www.youtube.com/watch?v={video_id}", flush=True)
    return video_id


def publish(yt, args):
    items=yt.videos().list(part="snippet,status",id=args.video_id).execute().get("items",[])
    if len(items)!=1 or items[0]["snippet"]["channelId"]!=args.channel_id:
        raise RuntimeError("Video does not belong to the confirmed channel.")
    v=items[0]; status=v["status"]
    if status["privacyStatus"]=="public":
        print(f"Already public: https://www.youtube.com/watch?v={args.video_id}",flush=True);return
    if status.get("uploadStatus")!="processed":
        raise RuntimeError("Video is not fully processed; leave it private.")
    body={"privacyStatus":"public"}
    body.update({k:status[k] for k in ("selfDeclaredMadeForKids","containsSyntheticMedia","license","embeddable","publicStatsViewable") if k in status})
    yt.videos().update(part="status",body={"id":args.video_id,"status":body}).execute()
    actual=yt.videos().list(part="status",id=args.video_id).execute()["items"][0]["status"]["privacyStatus"]
    if actual!="public":
        raise RuntimeError("YouTube has not confirmed public visibility. Inspect the video in YouTube Studio; do not circumvent restrictions.")
    print(f"Published: https://www.youtube.com/watch?v={args.video_id}",flush=True)


def schedule(yt, args):
    """Schedule only an owned, processed, never-published private video."""
    when = datetime.fromisoformat(args.publish_at.replace('Z', '+00:00'))
    if when.tzinfo is None or when <= datetime.now(timezone.utc):
        raise ValueError('Publish time must be a future timezone-aware ISO 8601 timestamp.')
    utc = when.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    items = yt.videos().list(part='snippet,status', id=args.video_id).execute().get('items', [])
    if len(items) != 1 or items[0]['snippet']['channelId'] != args.channel_id:
        raise RuntimeError('Video does not belong to the confirmed destination channel.')
    old = items[0]['status']
    if old.get('privacyStatus') != 'private' or old.get('uploadStatus') != 'processed':
        raise RuntimeError('Only a fully processed private video may be scheduled.')
    existing = old.get('publishAt')
    if existing:
        if datetime.fromisoformat(existing.replace('Z', '+00:00')) == when:
            print(f'Already scheduled: {args.video_id} for {utc}', flush=True)
            return
        raise RuntimeError('Video already has a different scheduled time; no change made.')
    status = {'privacyStatus': 'private', 'publishAt': utc}
    status.update({k: old[k] for k in ('selfDeclaredMadeForKids','containsSyntheticMedia','license','embeddable','publicStatsViewable') if k in old})
    yt.videos().update(part='status', body={'id': args.video_id, 'status': status}).execute()
    actual = yt.videos().list(part='status', id=args.video_id).execute()['items'][0]['status']
    confirmed = actual.get('publishAt')
    if actual.get('privacyStatus') != 'private' or not confirmed or datetime.fromisoformat(confirmed.replace('Z','+00:00')) != when:
        raise RuntimeError('YouTube did not confirm the requested schedule; inspect Studio.')
    print(f'Scheduled and confirmed: {args.video_id} for {utc}', flush=True)


def set_thumbnail(yt,args):
    items=yt.videos().list(part="snippet",id=args.video_id).execute().get("items",[])
    if len(items)!=1 or items[0]["snippet"]["channelId"]!=args.channel_id:
        raise RuntimeError("Thumbnail destination is not an owned video on the confirmed channel.")
    path=Path(args.file).resolve(strict=True)
    mime={".jpg":"image/jpeg",".jpeg":"image/jpeg",".png":"image/png"}.get(path.suffix.lower())
    if not mime or not path.is_file() or not (0<path.stat().st_size<=2_000_000):
        raise RuntimeError("Thumbnail must be a nonempty JPEG or PNG under 2 MB.")
    yt.thumbnails().set(videoId=args.video_id,media_body=MediaFileUpload(str(path),mimetype=mime)).execute()
    print("Thumbnail set successfully.",flush=True)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("connect")
    sub.add_parser("channel")
    prepare = sub.add_parser("ensure-playlists")
    prepare.add_argument("--channel-id", required=True)
    mythology = sub.add_parser("ensure-mythology-playlist")
    mythology.add_argument("--channel-id", required=True)
    send = sub.add_parser("upload-private")
    send.add_argument("--channel-id", required=True)
    send.add_argument("--file", required=True)
    send.add_argument("--title", required=True)
    send.add_argument("--description", required=True)
    send.add_argument("--playlist", choices=ALL_PLAYLISTS, required=True)
    send.add_argument("--language", choices=("hi", "en"))
    send.add_argument("--made-for-kids", action=argparse.BooleanOptionalAction, required=True)
    send.add_argument("--synthetic-media", action=argparse.BooleanOptionalAction, required=True)
    release=sub.add_parser("publish-approved")
    release.add_argument("--channel-id",required=True)
    release.add_argument("--video-id",required=True)
    release.add_argument("--confirm-public",action="store_true",required=True)
    scheduled=sub.add_parser('schedule-approved')
    scheduled.add_argument('--channel-id', required=True)
    scheduled.add_argument('--video-id', required=True)
    scheduled.add_argument('--publish-at', required=True, help='Future ISO 8601 time with UTC offset, e.g. 2026-12-01T09:00:00+05:30')
    thumb=sub.add_parser("set-thumbnail")
    thumb.add_argument("--channel-id",required=True)
    thumb.add_argument("--video-id",required=True)
    thumb.add_argument("--file",required=True)
    args = parser.parse_args()
    yt = service(interactive=args.command == "connect")
    if args.command in ("connect", "channel"):
        channel_id, title = channel(yt)
        print(f"Connected channel: {title} ({channel_id})", flush=True)
        return
    confirm_channel(yt, args.channel_id)
    if args.command == "ensure-playlists":
        ensure_playlists(yt)
    elif args.command == "ensure-mythology-playlist":
        ensure_playlists(yt,(MYTHOLOGY_PLAYLIST,))
    elif args.command == "publish-approved":
        publish(yt,args)
    elif args.command == 'schedule-approved':
        schedule(yt,args)
    elif args.command == "set-thumbnail":
        set_thumbnail(yt,args)
    else:
        upload(yt, args)


if __name__ == "__main__":
    try:
        main()
    except HttpError as error:
        print(f"YouTube API error: {error.resp.status} ({error.reason})", flush=True)
        raise SystemExit(1)
