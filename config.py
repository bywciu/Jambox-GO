CONFIG = {
    'host': '127.0.0.1',
    'port': 9137,
    'debug': False,
    'quality': 'high',
    'threaded': True,
    'hls': True,
    'tuners': 4,
    'epg_days': 7,
    'epg_refresh_hours': 12,
    'channel_refresh_hours': 24,
}

CREDENTIALS = {
    'username': '',
    'password': '',
}

def normalize_epg_days(value):
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        value = 7
    return max(1, min(7, value))

def _refresh_hours(value, default):
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        value = default
    return max(1, min(168, value))


def normalize_channel_refresh_hours(value):
    return _refresh_hours(value, CONFIG['channel_refresh_hours'])


def normalize_epg_refresh_hours(value):
    return _refresh_hours(value, CONFIG['epg_refresh_hours'])
