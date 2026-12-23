# TV Lineup Server

Serwer HDHomeRun i proxy HLS łączące kanały Jambox GO oraz bezpłatne kanały na żywo TVP VOD. Udostępnia wspólną playlistę M3U i EPG XMLTV dla Plex.

## Uruchomienie lokalne

```bash
python3 main.py
```

Przy pierwszym uruchomieniu program utworzy w katalogu `data`:

- `config.json`
- `credentials.json`
- `cookie.json`

Uzupełnij dane logowania Jambox w `data/credentials.json` i uruchom program ponownie. Kanały TVP VOD są pobierane z publicznego katalogu; pozycje wymagające logowania lub płatności są pomijane.

## Konfiguracja

Przykładowe `data/config.json`:

```json
{
    "host": "127.0.0.1",
    "port": 8080,
    "debug": false,
    "quality": "high",
    "threaded": true,
    "hls": true,
    "tuners": 4,
    "epg_days": 7,
    "channel_refresh_hours": 24
}
```

- `host` — adres hosta używany w adresach generowanych dla klientów.
- `port` — port HTTP proxy.
- `debug` — włącza logowanie diagnostyczne.
- `quality` — jakość strumienia.
- `threaded` — obsługa żądań w trybie wielowątkowym.
- `hls` — użycie strumieni HLS.
- `tuners` — liczba tunerów zgłaszana klientom HDHomeRun/Plex.
- `epg_days` — liczba dni EPG (od 1 do 7, domyślnie 7).
- `channel_refresh_hours` — odstęp odświeżania listy kanałów w godzinach (od 1 do 168, domyślnie 24).

Kanały TVP zaczynają się od numeru 1001 (TVP Info) i są dodawane do wspólnego EPG z kanałami Jambox. Numery TVP są zapisywane w `data/tvp_channel_numbers.json`, dzięki czemu nie zmieniają się przy zmianie kolejności katalogu TVP ani listy Jambox.

## Playlist i Plex / HDHomeRun

Playlistę M3U udostępnia endpoint:

```text
http://<host>:<port>/playlist.m3u
```

Dostępne są również endpointy HDHomeRun:

```text
/discover.json
/device.xml
/lineup.json
/lineup_status.json
```

## EPG

EPG jest dostępne w formacie XMLTV pod adresem:

```text
http://<host>:<port>/xmltv.xml
```

## Docker

```bash
docker compose up -d --build
```

Katalog `data` jest przechowywany poza kontenerem i zawiera konfigurację oraz dane potrzebne aplikacji.
