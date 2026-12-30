import json

from flask import Response


class HDHomeRunRoutes:
    def _base_url(self):
        return 'http://{}:{}'.format(self.public_host, self.port)

    def discover(self):
        base_url = self._base_url()

        return Response(
            json.dumps({
                'FriendlyName': 'TV Lineup Server',
                'Manufacturer': 'TV Lineup Server',
                'ModelNumber': 'TV-LINEUP',
                'FirmwareName': 'TV Lineup Server',
                'FirmwareVersion': '1.0',
                'DeviceID': '103B33B0',
                'DeviceAuth': 'none',
                'TunerCount': self.tuners,
                'UpgradeAvailable': 0,
                'BaseURL': base_url,
                'LineupURL': '{}/lineup.json'.format(base_url),
            }),
            mimetype='application/json',
        )

    def lineup(self):
        lineup = []
        for index, channel in enumerate(self.channels):
            item = {
                'GuideNumber': str(self._channel_number(channel, index)),
                'GuideName': self._channel_name(channel),
                'URL': '{}/auto/v{}'.format(self._base_url(), channel['tuner_id']),
            }
            if channel.get('video_quality') == 'HDTV':
                item['HD'] = 1
            lineup.append(item)

        return Response(
            json.dumps(lineup, ensure_ascii=False),
            mimetype='application/json',
        )

    def auto_channel(self, vchannel):
        return self.channel(vchannel - 1)

    def lineup_status(self):
        return Response(
            json.dumps({
                'ScanInProgress': 0,
                'ScanPossible': 0,
                'Source': 'Cable',
                'SourceList': ['Cable'],
            }),
            mimetype='application/json',
        )

    def device_xml(self):
        base_url = self._base_url()
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<root xmlns="urn:schemas-upnp-org:device-1-0">'
            '<specVersion><major>1</major><minor>0</minor></specVersion>'
            '<device>'
            '<deviceType>urn:schemas-upnp-org:device:MediaServer:1</deviceType>'
            '<friendlyName>TV Lineup Server</friendlyName>'
            '<manufacturer>TV Lineup Server</manufacturer>'
            '<modelName>TV-LINEUP</modelName>'
            '<modelNumber>TV-LINEUP</modelNumber>'
            '<serialNumber>TVLINEUP0001</serialNumber>'
            '<UDN>uuid:TVLINEUP0001</UDN>'
            '<presentationURL>{}</presentationURL>'
            '</device>'
            '</root>'
        ).format(base_url)

        return Response(xml, mimetype='application/xml')
