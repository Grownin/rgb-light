import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import analysis_index as cache


class CacheTests(unittest.TestCase):
    def test_invalidation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            song=root/'song.flac'
            light=root/'light.z'
            for file in (song,light,root/'id.rgbz',root/'map'):
                file.write_bytes(b'123')
            with patch.object(cache.pilot,'ROOT',root), \
                 patch.object(cache.nm,'filename',return_value=root/'map'), \
                 patch.object(cache.stem_light,'directory',return_value=root):
                idx={str(song):cache.entry(song,'id')}
                self.assertTrue(cache.ready(idx,song,{'id'}))
                self.assertFalse(cache.ready(idx,song,set()))
                with patch.object(cache.nm,'VERSION','changed'):
                    self.assertFalse(cache.ready(idx,song,{'id'}))
                song.write_bytes(b'1234')
                self.assertFalse(cache.ready(idx,song,{'id'}))
                idx[str(song)]=cache.entry(song,'id')
                light.unlink()
                self.assertFalse(cache.ready(idx,song,{'id'}))
