import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests
import helpers
from proxy import TVLineupServer

A = dict(name='A', number=1, sgtid=1, url='https://a/playlist.m3u8')
B = dict(name='B', number=2, sgtid=2, url='https://b/playlist.m3u8')
T = dict(name='TVP', source='tvp', provider_id='1', number=1001)


class ServerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(helpers, 'DATA_DIR', Path(tmp.name)))
        self.enterContext(patch.object(helpers, 'tvp_channel_numbers_file', Path(tmp.name)/'numbers.json'))
        self.server = self.make_server([A, B, T])
        self.server.session = Mock()
        self.client = self.server.app.test_client()

    def make_server(self, channels):
        return TVLineupServer(Mock(), Mock(), channels, 'localhost', 'localhost', 9137,
                              4, True, {'id': 'user'}, True)

    def test_routes_survive_refresh_and_restart(self):
        self.server._publish([B, T, dict(A, sgtid=4)])
        self.assertEqual(self.client.get('/auto/v1').status_code, 404)
        self.assertEqual(self.make_server([B]).lineup().json[0]['URL'], 'http://localhost:9137/auto/v2')
        self.assertFalse(self.server.app.debug)

    def test_numbers(self):
        for ids in ('AB', 'CAB'):
            rows = [dict(provider_id=i) for i in ids]
            helpers.assign_tvp_channel_numbers(rows, [])
        self.assertEqual([x['number'] for x in rows], [1003, 1001, 1002])

    def test_refresh_during_stream(self):
        s = self.server
        s.session.get.return_value.content = b'data'
        s.get_channel_playlist = Mock(return_value=('second.ts', 200, [], []))
        stream = s._hls_segments(A, 'first.ts')
        self.assertEqual(next(stream), b'data')
        s._publish([B])
        self.assertEqual(next(stream), b'data')
        s.get_channel_playlist.assert_called_once_with(A)

    def test_auth_retry(self):
        s = self.server
        s.jambox.get_token.side_effect = ['first', 'second']
        s.session.get.side_effect = [Mock(status_code=403), Mock(status_code=200,
            text='#EXTM3U\npart.ts', url='https://a/high/playlist.m3u8')]
        self.assertIn('https://a/high/part.ts', s.get_channel_playlist(A)[0])
        for call, token in zip(s.session.get.call_args_list, ['first','second']):
            self.assertIn('token='+token, call.args[0])

    def test_no_empty_success(self):
        s = self.server
        s.tvp.get_playlist.return_value = ('', 'url', [], [], 'h264')
        s._remux_tvp_hls = Mock(return_value=iter([]))
        with patch('streaming.sessions.shutil.which', return_value='ffmpeg'):
            self.assertEqual(self.client.get('/auto/v3').status_code, 502)

    def test_guide_fallback(self):
        s = self.server
        now = int(time.time())
        row = dict(start=now, end=now+3600, name='Jambox show')
        s.jambox.get_epg_chunk.return_value.json.return_value = {'chunk':{'1':[row]}, 'end':now+700000}
        s.tvp.get_programmes.return_value = {'1':[dict(row, name='TVP show')]}
        s.refresh_guide()
        restarted = self.make_server([A,B,T])
        restarted.tvp.get_programmes.side_effect = requests.Timeout()
        restarted.jambox.get_epg_chunk.return_value.json.return_value = {'chunk':{'1':[dict(row,name='Updated')]}, 'end':now+700000}
        restarted.refresh_guide()
        client = restarted.app.test_client()
        r = client.get('/xmltv.xml')
        self.assertIn(b'Updated', r.data)
        self.assertIn(b'TVP show', r.data)
        self.assertEqual(client.get('/xmltv.xml', headers={'If-None-Match':r.headers['ETag']}).status_code,304)

    def test_limit_retries(self):
        s = self.server
        s.jambox.get_token.return_value = 'test'
        s.session.get.return_value.status_code = 404
        with patch('streaming.hls.time.sleep'):
            self.assertEqual(s.get_channel_playlist(A)[1], 404)
        self.assertEqual(s.session.get.call_count, 3)

    def test_atomic_save(self):
        path = helpers.DATA_DIR / 'test.json'
        helpers.save_json(path, [1])
        with self.assertRaises(TypeError):
            helpers.save_json(path, [object()])
        self.assertEqual(helpers.load_json(path), [1])

    def test_stalled_stream(self):
        with patch('streaming.hls.time.monotonic', side_effect=[0, 46]):
            self.assertEqual(list(self.server._hls_segments(A)), [])

    def test_provider_outage(self):
        s = self.server
        s.jambox.get_epg_chunk.side_effect = requests.Timeout()
        now = int(time.time())
        s.tvp.get_programmes.return_value = {'1':[dict(start=now,end=now+120,name='TVP only')]}
        s.refresh_guide()
        r = self.client.get('/xmltv.xml')
        self.assertEqual(r.data.count(b'TVP only'), 1)
        self.assertIn(b'programme channel="tvp-1"', r.data)

    def test_disconnect(self):
        closed = []
        def feed():
            try:
                yield b'first'
                yield b'second'
            finally:
                closed.append(True)
        response = self.server._stream_response(feed())
        self.assertNotIn('Connection', response.headers)
        response.close()
        self.assertEqual(closed, [True])

    def test_waitress_stream(self):
        import threading
        import waitress
        s = self.server
        s.tvp.get_playlist.return_value = ('', 'url', [], [], 'h264')
        s._remux_tvp_hls = Mock(return_value=iter([b'video']))
        server = waitress.create_server(s.app, host='127.0.0.1', port=0)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            base = 'http://127.0.0.1:' + str(server.effective_port)
            with patch('streaming.sessions.shutil.which', return_value='ffmpeg'):
                response = requests.get(base + '/auto/v3', timeout=5)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.content, b'video')
        finally:
            server.close()
            thread.join(timeout=2)

    def test_bad_token(self):
        from api import API
        api = API.__new__(API)
        api.api_url = 'https://example.invalid/'
        api.auth = Mock()
        api.get_auth_headers = Mock()
        with patch('providers.jambox.requests.get') as get:
            get.return_value.json.return_value = {'error':'expired'}
            with self.assertRaises(ValueError):
                api.get_token()

    def test_bad_cache_does_not_reassign_ids(self):
        helpers.save_json(helpers.DATA_DIR / 'tuner_ids.json', {'a':1, 'b':1})
        with self.assertRaises(ValueError):
            self.server._publish([B])
        self.assertEqual(len(self.server.channels), 3)

    def test_restart_uses_remaining_guide_lifetime(self):
        import os
        now = int(time.time())
        row = dict(start=now, end=now+3600, name='Current')
        for provider, ids in [('jambox', ['1','2']), ('tvp', ['1'])]:
            path = helpers.DATA_DIR / (provider + '-epg.json')
            helpers.save_json(path, {key:[row] for key in ids})
            os.utime(path, (now-120, now-120))
        restarted = self.make_server([A,B,T])
        with patch('services.epg.time.time', return_value=now):
            self.assertEqual(restarted.refresh_guide(only_due=True), 12*3600-120)
        restarted.tvp.get_programmes.assert_not_called()
        restarted.jambox.get_epg_chunk.assert_not_called()
        restarted.guide_due['tvp'] = now-1
        restarted.tvp.get_programmes.return_value = {'1':[row]}
        restarted.refresh_guide(only_due=True)
        restarted.tvp.get_programmes.assert_called_once()
        restarted.jambox.get_epg_chunk.assert_not_called()

    def test_custom_guide_interval(self):
        import os
        now = int(time.time())
        path = helpers.DATA_DIR / 'tvp-epg.json'
        rows = {'1': [dict(start=now, end=now+3600, name='Current')]}
        helpers.save_json(path, rows)
        os.utime(path, (now-120, now-120))
        with patch('services.epg.time.time', return_value=now):
            server = TVLineupServer(Mock(), Mock(), [T], 'localhost', 'localhost',
                                    9137, 4, True, {}, False, epg_refresh_hours=3)
            self.assertEqual(server.refresh_guide(only_due=True), 3*3600-120)
            server.tvp.get_programmes.assert_not_called()
            server.tvp.get_programmes.return_value = rows
            self.assertEqual(server.refresh_guide(), 3*3600)
