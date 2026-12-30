# TV Lineup Server

Serwer HDHomeRun i proxy HLS łączące kanały Jambox GO oraz bezpłatne kanały na żywo TVP VOD. Udostępnia wspólną playlistę M3U i EPG XMLTV dla Plex.

## Uruchomienie lokalne

Wymagany jest Python 3.11+ oraz FFmpeg dostępny w PATH.

```bash
python3 -m pip install -r requirements.txt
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
    "port": 9137,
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
- `threaded` — Waitress używa co najmniej 8 wątków przy wartości true oraz 4 przy false.
- `hls` — użycie strumieni HLS.
- `tuners` — liczba tunerów zgłaszana klientom HDHomeRun/Plex.
- `epg_days` — liczba dni EPG (od 1 do 7, domyślnie 7).
- `channel_refresh_hours` — odstęp odświeżania listy kanałów w godzinach (od 1 do 168, domyślnie 24).

Kanały TVP zaczynają się od numeru 1001 i są dodawane do wspólnego EPG z kanałami Jambox.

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

## Aktualizacja i diagnostyka

Przed aktualizacją wykonaj kopię katalogu `data`. Pierwszy start przypisuje adresy tunerów według bieżącej kolejności kanałów. Odśwież listę w Plex i sprawdź zaplanowane nagrania. Zachowaj plik `data/tuner_ids.json` przy migracji. Wycofane adresy zwracają HTTP 404. Usunięcie pliku spowoduje ponowne przydzielenie adresów.

Endpoint `/health` sprawdza dostępność serwera i listy kanałów. Przewodnik odświeża się co 10 minut w tle. Każdy dostawca ma własną kopię EPG na dysku. Przed pobraniem pierwszych danych `/xmltv.xml` zwraca HTTP 503. Po awarii dostawcy serwer wykorzystuje jego ostatnią dostępną ramówkę do czasu wygaśnięcia wpisów.

Testy lokalne uruchom poleceniem `python -m unittest discover -s tests -v`.

## Struktura projektu

- `main.py` uruchamia aplikację, a `proxy.py` łączy moduły i rejestruje trasy HTTP.
- `config.py` zawiera ustawienia domyślne i reguły sprawdzania wartości. Ustawienia użytkownika pozostają w `data/config.json`.
- `providers/` zawiera klientów Jambox i TVP.
- `services/` odpowiada za listę kanałów, stałe identyfikatory tunerów, pobieranie EPG i zapis danych na dysku.
- `server/` generuje odpowiedzi HDHomeRun, playlisty i XMLTV.
- `streaming/` obsługuje sesje odtwarzania, segmenty HLS i procesy FFmpeg.
