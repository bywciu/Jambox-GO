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

    def build_channels():
        helpers.export_channels(jambox, config.get('hls', True))
        channels = helpers.load_json(helpers.channels_file)
        tvp_channels = tvp.get_channels()
        numbers = []
        for channel in channels:
            try:
                numbers.append(int(channel.get('number')))
            except (AttributeError, TypeError, ValueError):
                continue
        start_number = max(numbers, default=0) + 1
        for offset, channel in enumerate(tvp_channels):
            channel['number'] = start_number + offset
        channels.extend(tvp_channels)

        def channel_sort_key(item):
            index, channel = item
            try:
                number = int(channel.get('number'))
            except (AttributeError, TypeError, ValueError):
                return (1, index)
            return (0, number, index)

        return [
            channel
            for _, channel in sorted(
                enumerate(channels),
                key=channel_sort_key,
            )
        ]

    if helpers.check_channels():
        channels = build_channels()
    else:
        channels = helpers.load_json(helpers.channels_file)
        tvp_channels = tvp.get_channels()
        numbers = []
        for channel in channels:
            try:
                numbers.append(int(channel.get('number', 0)))
            except (AttributeError, TypeError, ValueError):
                continue
        start_number = max(numbers, default=0) + 1
        for offset, channel in enumerate(tvp_channels):
            channel['number'] = start_number + offset
        channels.extend(tvp_channels)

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
        threaded=config['threaded'],
        cookie=helpers.load_json(helpers.files[2]),
        debug=config['debug'],
        epg_days=helpers.normalize_epg_days(
            config.get('epg_days', helpers.CONFIG['epg_days'])
        ),
        channel_refresh=build_channels,
        channel_refresh_hours=refresh_hours,
    )


if __name__ == '__main__':
    main()
