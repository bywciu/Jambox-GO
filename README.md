# TV Lineup Server

Serwer HDHomeRun i proxy HLS Ĺ‚Ä…czÄ…ce kanaĹ‚y Jambox GO oraz bezpĹ‚atne kanaĹ‚y na ĹĽywo TVP VOD. UdostÄ™pnia wspĂłlnÄ… playlistÄ™ M3U i EPG XMLTV dla Plex.

## Uruchomienie lokalne

Wymagany jest Python 3.11+ oraz FFmpeg dostÄ™pny w PATH.

```bash
python3 -m pip install -r requirements.txt
python3 main.py
```

Przy pierwszym uruchomieniu program utworzy w katalogu `data`:

- `config.json`
- `credentials.json`
- `cookie.json`

UzupeĹ‚nij dane logowania Jambox w `data/credentials.json` i uruchom program ponownie. KanaĹ‚y TVP VOD sÄ… pobierane z publicznego katalogu; pozycje wymagajÄ…ce logowania lub pĹ‚atnoĹ›ci sÄ… pomijane.

## Konfiguracja

PrzykĹ‚adowe `data/config.json`:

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
    "epg_refresh_hours": 12,
    "channel_refresh_hours": 24
}
```

- `host` â€” adres hosta uĹĽywany w adresach generowanych dla klientĂłw.
- `port` â€” port HTTP proxy.
- `debug` â€” wĹ‚Ä…cza logowanie diagnostyczne.
- `quality` â€” jakoĹ›Ä‡ strumienia.
- `threaded` â€” Waitress uĹĽywa co najmniej 8 wÄ…tkĂłw przy wartoĹ›ci true oraz 4 przy false.
- `hls` â€” uĹĽycie strumieni HLS.
- `tuners` â€” liczba tunerĂłw zgĹ‚aszana klientom HDHomeRun/Plex.
- `epg_days` â€” liczba dni EPG (od 1 do 7, domyĹ›lnie 7).
- `epg_refresh_hours` â€” odstÄ™p odĹ›wieĹĽania EPG w peĹ‚nych godzinach (od 1 do 168, domyĹ›lnie 12). Ustaw odstÄ™p krĂłtszy niĹĽ okres objÄ™ty przewodnikiem.
- `channel_refresh_hours` â€” odstÄ™p odĹ›wieĹĽania listy kanaĹ‚Ăłw w godzinach (od 1 do 168, domyĹ›lnie 24).

KanaĹ‚y TVP zaczynajÄ… siÄ™ od numeru 1001 i sÄ… dodawane do wspĂłlnego EPG z kanaĹ‚ami Jambox.

## Playlist i Plex / HDHomeRun

PlaylistÄ™ M3U udostÄ™pnia endpoint:

```text
http://<host>:<port>/playlist.m3u
```

DostÄ™pne sÄ… rĂłwnieĹĽ endpointy HDHomeRun:

```text
/discover.json
/device.xml
/lineup.json
/lineup_status.json
```

## EPG

EPG jest dostÄ™pne w formacie XMLTV pod adresem:

```text
http://<host>:<port>/xmltv.xml
```

## Docker

```bash
docker compose up -d --build
```

Katalog `data` jest przechowywany poza kontenerem i zawiera konfiguracjÄ™ oraz dane potrzebne aplikacji.

## Aktualizacja i diagnostyka

Przed aktualizacjÄ… wykonaj kopiÄ™ katalogu `data`. Pierwszy start przypisuje adresy tunerĂłw wedĹ‚ug bieĹĽÄ…cej kolejnoĹ›ci kanaĹ‚Ăłw. OdĹ›wieĹĽ listÄ™ w Plex i sprawdĹş zaplanowane nagrania. Zachowaj plik `data/tuner_ids.json` przy migracji. Wycofane adresy zwracajÄ… HTTP 404. UsuniÄ™cie pliku spowoduje ponowne przydzielenie adresĂłw.

Endpoint `/health` sprawdza dostÄ™pnoĹ›Ä‡ serwera i listy kanaĹ‚Ăłw. Serwer odĹ›wieĹĽa EPG kaĹĽdego dostawcy domyślnie co 12 godzin od zapisu jego pliku w katalogu `data`. Ponowne uruchomienie zachowuje pozostaĹ‚y czas. Brak danych, wygaĹ›niÄ™cie ramĂłwki lub dodanie kanaĹ‚u moĹĽe wymusiÄ‡ wczeĹ›niejsze pobranie. Przed pobraniem pierwszych danych `/xmltv.xml` zwraca HTTP 503. Po awarii dostawcy serwer wykorzystuje jego ostatniÄ… dostÄ™pnÄ… ramĂłwkÄ™ do czasu wygaĹ›niÄ™cia wpisĂłw.

## Napisy TVP

JeĹ›li TVP udostÄ™pnia napisy WebVTT ze znacznikami czasu, serwer dodaje do strumienia tunera oddzielne Ĺ›cieĹĽki napisĂłw DVB. Wybierz napisy w odtwarzaczu obsĹ‚ugujÄ…cym ten format. DostÄ™pnoĹ›Ä‡ tekstu zaleĹĽy od programu. Obraz i dĹşwiÄ™k pozostajÄ… bez zmian. Docker instaluje Pillow i czcionkÄ™ DejaVu Sans. Przy uruchomieniu lokalnym zaktualizuj zaleĹĽnoĹ›ci i zainstaluj DejaVu Sans lub Arial.

Testy lokalne uruchom poleceniem `python -m unittest discover -s tests -v`.

## Struktura projektu

- `main.py` uruchamia aplikacjÄ™, a `proxy.py` Ĺ‚Ä…czy moduĹ‚y i rejestruje trasy HTTP.
- `config.py` zawiera ustawienia domyĹ›lne i reguĹ‚y sprawdzania wartoĹ›ci. Ustawienia uĹĽytkownika pozostajÄ… w `data/config.json`.
- `providers/` zawiera klientĂłw Jambox i TVP.
- `services/` odpowiada za listÄ™ kanaĹ‚Ăłw, staĹ‚e identyfikatory tunerĂłw, pobieranie EPG i zapis danych na dysku.
- `server/` generuje odpowiedzi HDHomeRun, playlisty i XMLTV.
- `streaming/` obsĹ‚uguje sesje odtwarzania, segmenty HLS i procesy FFmpeg.
