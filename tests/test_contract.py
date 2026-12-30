"""Public tuner and playlist contracts using offline provider fixtures."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree

import helpers
from proxy import TVLineupServer


class ContractTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(helpers, 'DATA_DIR', Path(tmp)))
        self.tvp = Mock()
        self.tvp.get_playlist.return_value = (
            '#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\npart.m4s',
            'https://example.org/live/video.m3u8',
            [dict(NAME='Polski', LANGUAGE='pl', URI='audio', DEFAULT='YES')],
            [dict(NAME='Polski', LANGUAGE='pl', URI='subs')])
        self.tvp.session.get.return_value = Mock(text='#EXTM3U\npart.vtt', url='https://example.org/subs/index.m3u8')
        self.server = TVLineupServer(Mock(), self.tvp, [
            dict(name='TVP', source='tvp', provider_id='12', number=1001, video_quality='HDTV'),
            dict(name='A & B', number=50, sgtid=12, url='https://example.org/playlist.m3u8')
        ], 'localhost', 'localhost', 9137, 4, True, {}, False)
        self.client = self.server.app.test_client()

    def test_device(self):
        self.assertEqual(self.client.get('/discover.json').json['DeviceID'], '103B33B0')
        self.assertEqual(self.client.get('/lineup_status.json').json['Source'], 'Cable')
        ElementTree.fromstring(self.client.get('/device.xml').data)
        self.assertEqual(self.client.get('/lineup.json').json[1], dict(
            GuideName='TVP', GuideNumber='1001', HD=1, URL='http://localhost:9137/auto/v2'))
        self.assertIn(b'http://localhost:9137/1', self.client.get('/playlist.m3u').data)

    def test_hls(self):
        master = self.client.get('/tvp/hls/2.m3u8').data
        for group in ('audio', 'subs', 'video'):
            self.assertIn(f'/tvp/hls/2/{group}/0.m3u8'.encode(), master)
        video = self.client.get('/tvp/hls/2/video/0.m3u8').data
        self.assertIn(b'https://example.org/live/init.mp4', video)
        self.assertIn(b'https://example.org/live/part.m4s', video)
        self.assertIn(b'https://example.org/subs/part.vtt', self.client.get('/tvp/hls/2/subs/0.m3u8').data)
        self.assertEqual(self.client.get('/tvp/hls/1.m3u8').status_code, 404)

    def test_xml(self):
        self.assertEqual(self.client.get('/xmltv.xml').status_code, 503)
        self.server.guide = self.server._xml_bytes({
            'tvp:12': [dict(name='Film & News', start=1000, end=2000, programme_id='123')]
        }, self.server.channels), 'test'
        root = ElementTree.fromstring(self.client.get('/xmltv.xml').data)
        self.assertEqual(len(root.findall('programme')), 1)
        programme = root.find('programme')
        self.assertEqual(programme.get('channel'), 'tvp-12')
        self.assertEqual(programme.findtext('title'), 'Film & News')
        self.assertEqual(programme.findtext('episode-num'), '123')

    def test_cached_startup(self):
        from services.channels import load_channels
        from api import API
        from tvp import TVP
        from providers import jambox, tvp
        self.assertIs(API, jambox.API)
        self.assertIs(TVP, tvp.TVP)
        self.enterContext(patch.object(helpers, 'channels_file', helpers.DATA_DIR / 'channels.list'))
        self.enterContext(patch.object(helpers, 'tvp_channel_numbers_file', helpers.DATA_DIR / 'numbers.json'))
        helpers.save_json(helpers.channels_file, [dict(name='A', sgtid=1, url='https://example.org/a')])
        self.tvp.get_channels.return_value = [dict(name='TVP', source='tvp', provider_id='12')]
        api = Mock()
        first = load_channels(api, self.tvp, {}, refresh=False)
        api.get_asset.assert_not_called()
        self.tvp.get_channels.side_effect = TimeoutError()
        self.assertEqual(first, load_channels(api, self.tvp, {}, refresh=False))

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg required')
    def test_fragmented_mp4_with_audio(self):
        source = subprocess.run([
            'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=s=320x180:r=25',
            '-f', 'lavfi', '-i', 'anullsrc', '-t', '2', '-c:v', 'libx264', '-c:a', 'aac',
            '-movflags', 'frag_keyframe+empty_moov+default_base_moof', '-f', 'mp4', 'pipe:1',
        ], capture_output=True, check=True, timeout=20).stdout
        output = b''.join(self.server._remux_mp4(iter([source])))
        self.assertEqual(output[:1], b'G')
        decoded = subprocess.run([
            'ffmpeg', '-v', 'error', '-i', 'pipe:0', '-map', '0:v', '-map', '0:a',
            '-f', 'null', '-',
        ], input=output, capture_output=True, check=True, timeout=20)
        self.assertEqual(decoded.stderr, b'')
