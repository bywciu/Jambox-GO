def master_playlist(video_url, audio, subtitles, track_url):
    """Use local rendition paths for clients and upstream paths for FFmpeg."""
    lines = ['#EXTM3U', '#EXT-X-VERSION:6']
    for kind, group, tracks in (('AUDIO', 'audio', audio), ('SUBTITLES', 'subs', subtitles)):
        for index, track in enumerate(tracks):
            attrs = [
                'TYPE=' + kind, 'GROUP-ID="' + group + '"',
                'NAME="' + track.get('NAME', str(index)).replace('"', '') + '"',
                'URI="{}"'.format(track_url(group, index, track)),
            ]
            for key in ('LANGUAGE', 'CHARACTERISTICS'):
                if track.get(key):
                    attrs.append('{}="{}"'.format(key, track[key].replace('"', '')))
            for key in ('DEFAULT', 'AUTOSELECT', 'FORCED'):
                if track.get(key) in ('YES', 'NO'):
                    attrs.append(key + '=' + track[key])
            lines.append('#EXT-X-MEDIA:' + ','.join(attrs))
    variant = '#EXT-X-STREAM-INF:BANDWIDTH=20000000'
    if audio:
        variant += ',AUDIO="audio"'
    if subtitles:
        variant += ',SUBTITLES="subs"'
    lines.extend([variant, video_url])
    return '\n'.join(lines) + '\n'
