"""User-local configuration. Keep channel identities and credentials out of Git."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'config.json'
values = json.loads(CONFIG.read_text()) if CONFIG.is_file() else {}
CHANNEL_ID = os.environ.get('YOUTUBE_CHANNEL_ID', values.get('channel_id', ''))
BRAND = values.get('brand', 'this channel')

def require_channel():
    if not CHANNEL_ID or not CHANNEL_ID.startswith('UC'):
        raise RuntimeError('Set channel_id in config.json after running youtube/uploader.py connect.')
    return CHANNEL_ID
