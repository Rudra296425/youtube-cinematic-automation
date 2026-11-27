import sys
import tempfile
import unittest
from datetime import datetime
import json
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'youtube'))
import catch_up


class QueueTests(unittest.TestCase):
    def test_cutoff_and_no_future_network_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'week-example';folder.mkdir()
            (folder/'queue.json').write_text(json.dumps([
                {'id':'morning','publish_at':'2030-01-01T09:00:00+05:30'},
                {'id':'afternoon','publish_at':'2030-01-01T15:00:00+05:30'},
                {'id':'evening','publish_at':'2030-01-01T18:00:00+05:30'}]))
            entries=catch_up.load_entries(Path(tmp))
            cutoff=datetime.fromisoformat('2030-01-01T16:00:00+05:30')
            self.assertEqual([e['id'] for e in entries if e['when']<=cutoff],['morning','afternoon'])
            with patch.object(catch_up.uploader,'service',side_effect=AssertionError('Network call not allowed')):
                catch_up.catch_up(entries,datetime.fromisoformat('2030-01-01T08:00:00+05:30'))

    def test_reject_naive_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'week-example';folder.mkdir()
            (folder/'queue.json').write_text(json.dumps([{'id':'bad','publish_at':'2030-01-01T09:00:00'}]))
            with self.assertRaises(RuntimeError):catch_up.load_entries(Path(tmp))

if __name__=='__main__': unittest.main()
