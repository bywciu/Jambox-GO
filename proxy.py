"""Application assembly and server lifecycle."""
import logging
import threading

import requests
from flask import Flask

import helpers
from config import normalize_epg_refresh_hours
from server.hdhomerun import HDHomeRunRoutes
from server.playlist import PlaylistRoutes
from server.xmltv import XMLTVRoutes
from services.channels import ChannelRegistry
from services.epg import GuideService
from streaming.sessions import PlaybackSessions


class TVLineupServer(ChannelRegistry, GuideService, PlaybackSessions,
                     HDHomeRunRoutes, PlaylistRoutes, XMLTVRoutes):
    def __init__(
        self,
        jambox,
        tvp,
        channels,
        host,
        public_host,
        port,
        tuners,
        threaded,
        cookie,
        debug,
        epg_days=7,
        channel_refresh=None,
        channel_refresh_hours=24,
        epg_refresh_hours=None,
    ):
        self.jambox = jambox
        self.tvp = tvp
        self.token = ''
        self.user = ''
        self.auth_lock = threading.Lock()
        self._publish(channels)
        self.public_host = public_host
        self.port = int(port)
        self.tuners = int(tuners)
        self.cookie = cookie
        self.epg_days = helpers.normalize_epg_days(epg_days)
        self.epg_refresh_seconds = normalize_epg_refresh_hours(epg_refresh_hours) * 3600
        self.channel_refresh = channel_refresh
        self.channel_refresh_seconds = helpers.normalize_channel_refresh_hours(channel_refresh_hours) * 3600
        self.session = requests.Session()
        self.guide_event = threading.Event()
        self._restore_guide()
        self.host = host
        self.workers = max(8, self.tuners + 4) if threaded else 4
        self.app = Flask('TV Lineup Server')

        logging.getLogger('werkzeug').setLevel(
            logging.INFO if debug else logging.WARNING
        )

        self.app.route('/<int:channel_id>')(self.channel)
        self.app.route('/stream/<int:channel_id>')(self.channel)
        self.app.route('/auto/v<int:vchannel>')(self.auto_channel)
        self.app.route('/tvp/hls/<int:vchannel>.m3u8')(self.tvp_hls_master)
        self.app.route('/tvp/hls/<int:vchannel>/<string:kind>/<int:track_index>.m3u8')(self.tvp_hls_track)
        self.app.route('/playlist.m3u')(self.playlist)
        self.app.route('/discover.json')(self.discover)
        self.app.route('/lineup.json')(self.lineup)
        self.app.route('/lineup_status.json')(self.lineup_status)
        self.app.route('/device.xml')(self.device_xml)
        self.app.route('/xmltv.xml')(self.xmltv)

        self.app.route('/health')(lambda: ('ok', 200) if self.channels else ('empty', 503))

    def serve(self):
        from waitress import serve
        threading.Thread(target=self._guide_loop, daemon=True).start()
        if self.channel_refresh is not None:
            threading.Thread(target=self._channel_refresh_loop, daemon=True).start()
        serve(self.app, host=self.host, port=self.port, threads=self.workers,
              expose_tracebacks=False)
