import html
import re
from datetime import datetime, timezone

from flask import Response, request


class XMLTVRoutes:
    @staticmethod
    def _strip_html(value):
        if not value:
            return ''
        value = re.sub(r'<br\s*/?>', '\n', value, flags=re.IGNORECASE)
        value = re.sub(r'<[^>]+>', '', value)
        return html.unescape(value).strip()

    @staticmethod
    def _xml_escape(value):
        return html.escape(str(value), quote=True)

    @staticmethod
    def _xmltv_time(timestamp):
        return datetime.fromtimestamp(timestamp, timezone.utc).strftime('%Y%m%d%H%M%S +0000')

    def xmltv(self):
        snapshot = self.guide
        if snapshot is None:
            return Response('Guide initializing', status=503, headers={'Retry-After': '30'})
        body, etag = snapshot
        response = Response(body, mimetype='application/xml')
        response.set_etag(etag)
        return response.make_conditional(request)

    def _xml_bytes(self, programs, channels):
        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<tv generator-info-name="TV Lineup Server">',
        ]

        channel_groups = {}
        for index, channel in enumerate(channels):
            channel_id = self._channel_epg_id(channel, index, channels)
            channel_groups.setdefault(channel_id, []).append((index, channel))

        for channel_id, group in channel_groups.items():
            lines.extend([
                '  <channel id="{}">'.format(self._xml_escape(channel_id)),
                *[
                    '    <display-name>{}</display-name>'.format(
                        self._xml_escape(name)
                    )
                    for name in dict.fromkeys(
                        self._channel_name(channel)
                        for _, channel in group
                    )
                ],
                *[
                    '    <icon src="{}" />'.format(self._xml_escape(logo))
                    for logo in dict.fromkeys(
                        channel.get('logo')
                        for _, channel in group
                        if channel.get('logo')
                    )
                ],
                *[
                    '    <lcn>{}</lcn>'.format(
                        self._channel_number(channel, index)
                    )
                    for index, channel in group
                ],
                '  </channel>',
            ])

        seen_programmes = set()
        ordered_programmes = []
        for index, channel in enumerate(channels):
            sgtid = self._identity(channel)
            channel_id = self._channel_epg_id(channel, index, channels)

            normalized_entries = []
            for entry in programs.get(sgtid, []):
                try:
                    start = int(entry.get('start'))
                    end = int(entry.get('end'))
                except (TypeError, ValueError):
                    continue

                name = entry.get('name')
                if end <= start or not name:
                    continue

                normalized_entry = dict(entry)
                normalized_entry['start'] = start
                normalized_entry['end'] = end
                normalized_entries.append(normalized_entry)

            entries = sorted(
                normalized_entries,
                key=lambda entry: entry['start'],
            )

            for entry in entries:
                start = entry['start']
                end = entry['end']
                name = entry.get('name')

                key = (channel_id, start, end, name)
                if key in seen_programmes:
                    continue
                seen_programmes.add(key)

                ordered_programmes.append((
                    start,
                    channel_id,
                    end,
                    name,
                    self._strip_html(entry.get('description')),
                    channel.get('video_quality'),
                    str(entry.get('programme_id') or ''),
                ))

        # Keep programme records in a single chronological order across all
        # channels. Some guide importers associate records incorrectly when
        # each channel's full schedule is emitted as a separate block.
        for start, channel_id, end, name, description, video_quality, programme_id in sorted(ordered_programmes):
            lines.append(
                '  <programme channel="{}" start="{}" stop="{}">'.format(
                    self._xml_escape(channel_id),
                    self._xmltv_time(start),
                    self._xmltv_time(end),
                )
            )
            lines.append('    <title>{}</title>'.format(self._xml_escape(name)))
            if description:
                lines.append('    <desc>{}</desc>'.format(self._xml_escape(description)))
            if programme_id:
                lines.append(
                    '    <episode-num system="https://vod.tvp.pl/">{}</episode-num>'.format(
                        self._xml_escape(programme_id)
                    )
                )
            if video_quality:
                lines.extend([
                    '    <video>',
                    '      <quality>{}</quality>'.format(self._xml_escape(video_quality)),
                    '    </video>',
                ])
            lines.append('  </programme>')

        lines.append('</tv>')

        return ('\n'.join(lines) + '\n').encode('utf-8')
