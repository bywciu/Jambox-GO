import helpers
import const
from api import API
from proxy import TVLineupServer
from tvp import TVP

def main():
    files_ready, credentials_ready = helpers.check_files()

    if not files_ready or not credentials_ready:
        helpers.log(helpers.ERROR, const.CONFIG_FILES_ERR)
        return

    config = helpers.load_json(helpers.files[0])
    credentials = helpers.load_json(helpers.files[1])
    cookie = helpers.load_json(helpers.files[2])

    helpers.set_debug(config.get('debug', False))

    jambox = API(credentials, cookie)

    tvp = TVP()

    def build_channels(refresh=True):
        if refresh or helpers.check_channels():
            try:
                helpers.export_channels(jambox, config.get('hls', True))
            except Exception as exc:
                if helpers.check_channels():
                    raise
                helpers.log(helpers.INFO, 'Using cached Jambox lineup: {}'.format(type(exc).__name__))
        channels = helpers.load_json(helpers.channels_file)
        tvp_cache = helpers.DATA_DIR / 'tvp_channels.json'
        try:
            tvp_channels = tvp.get_channels()
            if not tvp_channels:
                raise ValueError('Empty TVP lineup')
            helpers.save_json(tvp_cache, tvp_channels)
        except Exception as exc:
            if not tvp_cache.exists():
                raise
            helpers.log(helpers.INFO, 'Using cached TVP lineup: {}'.format(type(exc).__name__))
            tvp_channels = helpers.load_json(tvp_cache)
        helpers.assign_tvp_channel_numbers(tvp_channels, channels)
        return channels + tvp_channels

    channels = build_channels(refresh=False)

    refresh_hours = helpers.normalize_channel_refresh_hours(
        config.get('channel_refresh_hours', helpers.CONFIG['channel_refresh_hours'])
    )

    TVLineupServer(
        jambox=jambox,
        tvp=tvp,
        channels=channels,
        host='0.0.0.0',
        public_host=config['host'],
        port=config['port'],
        tuners=config.get('tuners', 4),
        threaded=config.get('threaded', True),
        cookie=helpers.load_json(helpers.files[2]),
        debug=config.get('debug', False),
        epg_days=helpers.normalize_epg_days(
            config.get('epg_days', helpers.CONFIG['epg_days'])
        ),
        channel_refresh=build_channels,
        channel_refresh_hours=refresh_hours,
    ).serve()


if __name__ == '__main__':
    main()
