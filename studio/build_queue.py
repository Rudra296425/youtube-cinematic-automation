"""Combine reviewed render outputs into a chronological local publishing queue."""
import argparse
import csv
from datetime import datetime
import json
from pathlib import Path


def build(shorts, long_entries, out):
    entries = []
    for source in [*shorts, *long_entries]:
        data = json.loads(source.read_text())
        entries.extend(data if isinstance(data, list) else [data])
    if not entries:
        raise ValueError('No reviewed entries provided.')
    seen = set()
    for e in entries:
        required = ('id','title','category','video_file','publish_at','made_for_kids','synthetic_media','duration_seconds')
        if any(k not in e for k in required): raise ValueError('Incomplete reviewed entry')
        if e['id'] in seen: raise ValueError(f'Duplicate ID: {e["id"]}')
        seen.add(e['id'])
        path = Path(e['video_file']).resolve(strict=True)
        if path.suffix.lower() != '.mp4' or not path.stat().st_size: raise ValueError('Invalid video file')
        e['video_file'] = str(path)
        if not datetime.fromisoformat(e['publish_at'].replace('Z','+00:00')).tzinfo: raise ValueError('Missing timezone')
        keys = ('description',) if e['category']=='Hindu Mythology' else ('script','source','hashtags')
        if any(k not in e for k in keys): raise ValueError('Missing publication metadata')
    entries.sort(key=lambda e: datetime.fromisoformat(e['publish_at'].replace('Z','+00:00')))
    out.parent.mkdir(parents=True,exist_ok=True)
    if out.exists(): raise FileExistsError('Queue already exists; choose a new output or explicitly review and replace.')
    out.write_text(json.dumps(entries,indent=2,ensure_ascii=False))
    with out.with_name('content-calendar.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.writer(f);writer.writerow(['Intended publish time','Category','Title','File'])
        writer.writerows((e['publish_at'],e['category'],e['title'],e['video_file']) for e in entries)
    print(f'Prepared {len(entries)} local queue entries; no uploads performed.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--shorts',type=Path,action='append',default=[])
    p.add_argument('--long-entries',type=Path,action='append',default=[]);p.add_argument('--out',type=Path,required=True)
    a=p.parse_args();build(a.shorts,a.long_entries,a.out)
