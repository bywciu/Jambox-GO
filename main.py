from functools import partial

import const
import helpers
from providers.jambox import API
from providers.tvp import TVP
from proxy import TVLineupServer
from services.channels import load_channels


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

    build_channels = partial(load_channels, jambox, tvp, config)
    channels = build_channels(refresh=False)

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
        epg_days=config.get('epg_days', helpers.CONFIG['epg_days']),
        epg_refresh_hours=config.get('epg_refresh_hours'),
        channel_refresh=build_channels,
        channel_refresh_hours=config.get('channel_refresh_hours', helpers.CONFIG['channel_refresh_hours']),
    ).serve()


if __name__ == '__main__':
    main()
