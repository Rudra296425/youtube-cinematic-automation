"""Track channel and playlist performance using the official Data API."""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from statistics import median

import uploader
import settings
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

ROOT = Path(__file__).resolve().parent
CHANNEL_ID = settings.CHANNEL_ID
ANALYTICS_TOKEN = ROOT / "analytics_token.json"
ANALYTICS_SCOPES = ["https://www.googleapis.com/auth/youtube.readonly", "https://www.googleapis.com/auth/yt-analytics.readonly"]
METRICS = "views,engagedViews,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained,subscribersLost,shares"


def advanced_credentials(interactive=False):
    settings.require_channel()
    creds=None
    if ANALYTICS_TOKEN.exists():
        creds=Credentials.from_authorized_user_file(str(ANALYTICS_TOKEN),ANALYTICS_SCOPES)
        if creds.expired and creds.refresh_token:
            try: creds.refresh(Request())
            except RefreshError:
                if not interactive: raise
                creds=None
    if not creds or not creds.valid:
        if not interactive: raise RuntimeError("Advanced analytics requires read-only authorization.")
        flow=InstalledAppFlow.from_client_secrets_file(str(uploader.CLIENT),ANALYTICS_SCOPES)
        creds=flow.run_local_server(port=0,open_browser=False,timeout_seconds=600,prompt="consent")
    if not creds.has_scopes(ANALYTICS_SCOPES): raise RuntimeError("Required analytics permissions were not granted.")
    yt=build("youtube","v3",credentials=creds,cache_discovery=False)
    uploader.confirm_channel(yt,CHANNEL_ID)
    uploader.private_write(ANALYTICS_TOKEN,creds.to_json())
    return creds


def advanced_report(interactive=False):
    creds=advanced_credentials(interactive)
    api=build("youtubeAnalytics","v2",credentials=creds,cache_discovery=False)
    end=datetime.now(timezone.utc).date(); start=end-timedelta(days=27)
    response=api.reports().query(ids=f"channel=={CHANNEL_ID}",startDate=start.isoformat(),endDate=end.isoformat(),
        dimensions="video",metrics=METRICS,sort="-views",maxResults=200).execute()
    cols=[c["name"] for c in response.get("columnHeaders",[])]
    rows=[dict(zip(cols,row)) for row in response.get("rows",[])]
    return {"status":"connected","start_date":start.isoformat(),"requested_end_date":end.isoformat(),
            "rows":rows,"method":"Top 200 videos in the last 28 days. YouTube data can lag. Missing rows and metrics are not zero; engaged views are not the same as qualified YPP views."}


def snapshot():
    settings.require_channel()
    yt = uploader.service()
    uploader.confirm_channel(yt, CHANNEL_ID)
    channel = yt.channels().list(part="statistics", id=CHANNEL_ID).execute()["items"][0]
    memberships = defaultdict(set)
    for name, pid in uploader.playlists(yt).items():
        if name not in uploader.ALL_PLAYLISTS:
            continue
        for item in uploader.all_items(yt.playlistItems(), part="snippet", playlistId=pid):
            memberships[item["snippet"]["resourceId"]["videoId"]].add(name)
    rows=[]
    ids=list(memberships)
    for i in range(0,len(ids),50):
        results=yt.videos().list(part="snippet,status,statistics,contentDetails", id=",".join(ids[i:i+50])).execute()
        for item in results.get("items",[]):
            if item["snippet"]["channelId"] != CHANNEL_ID: continue
            stats=item.get("statistics",{}); pub=item["snippet"]["publishedAt"]
            rows.append({"id":item["id"],"title":item["snippet"]["title"],"playlists":sorted(memberships[item["id"]]),
                         "published_at":pub,"privacy":item["status"]["privacyStatus"],"duration":item["contentDetails"]["duration"],
                         "views":int(stats.get("viewCount",0)),"likes":int(stats.get("likeCount",0)),"comments":int(stats.get("commentCount",0))})
    now=datetime.now(timezone.utc)
    eligible=defaultdict(list)
    for r in rows:
        age=now-datetime.fromisoformat(r["published_at"].replace("Z","+00:00"))
        if r["privacy"]=="public" and age.total_seconds()>=48*3600:
            for cat in r["playlists"]: eligible[cat].append(r["views"])
    categories=[{"category":name,"eligible_count":len(eligible[name]), "median_views":median(eligible[name]) if eligible[name] else None} for name in uploader.CATEGORIES]
    try:
        advanced=advanced_report()
        lookup={row.get("video"):row for row in advanced["rows"]}
        for row in rows:
            if row["id"] in lookup: row["advanced"]=lookup[row["id"]]
        print(f"Advanced analytics: {len(advanced['rows'])} reporting rows (data may lag).")
    except (RuntimeError,RefreshError,HttpError) as error:
        status=error.resp.status if isinstance(error,HttpError) else type(error).__name__
        advanced={"status":"unavailable","reason":str(status)}
        print(f"Advanced analytics unavailable ({status}); basic metrics captured. Reauthorization or API access may be required.")
    mythology=[r for r in rows if uploader.MYTHOLOGY_PLAYLIST in r["playlists"]]
    report={"captured_at":now.isoformat(),"channel":channel.get("statistics",{}),"videos":rows,"categories":categories,"mythology_videos":mythology,"advanced_analytics":advanced,
            "method":"Only public videos at least 48 hours old; do not infer winners with fewer than three videos per category. Data API view counts are public views, not qualified YPP views."}
    path=ROOT/"analytics"/f"{now:%Y-%m-%dT%H%M%SZ}.json";path.parent.mkdir(exist_ok=True)
    uploader.private_write(path,json.dumps(report,indent=2))
    print(f"Analytics snapshot: {len(rows)} videos; {sum(r['privacy']=='public' for r in rows)} public")
    print(f"Channel subscribers: {report['channel'].get('subscriberCount','unavailable')}")
    print(f"Report: {path}")
    if any(c["eligible_count"]<3 for c in categories): print("Not enough comparable data to rank all categories yet.")
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connect-advanced",action="store_true",help="Authorize the additional read-only analytics scope")
    args=parser.parse_args()
    if args.connect_advanced:
        report=advanced_report(interactive=True)
        print(f"Advanced analytics connected: {len(report['rows'])} reporting rows.")
    else: snapshot()
