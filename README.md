# gigaset-info

A small self-hosted replacement for the discontinued Gigaset **Info Services** (`info.gigaset.net`). It shows a short weather report on the handset screensaver, plus status lines from **Home Assistant**, such as "washing machine running" or "dishwasher done".

<p>
  <img src="media/Gigaset_was_loopt.jpg" width="260" alt="Handset screensaver: date, temperature, weather, rain forecast and 'Was loopt'">
  <img src="media/Gigaset_was+vaat_loopt.jpg" width="260" alt="Handset screensaver with two status lines: 'Was loopt' and 'Vaatwas loopt'">
  <img src="media/Gigaset_was+vaat_klaar_v2.jpg" width="260" alt="Handset screensaver with 'Was klaar' and 'Vaatwas klaar'">
</p>

The texts on the handset are in Dutch ("Was loopt" = washing machine running, "klaar" = done, "Droog tot 22:00" = dry until 22:00). The status texts come from Home Assistant, so you can use any language there. The weather texts are in `app.py`.

Tested with a **Gigaset N300A IP** base (web UI "COMFORT 5xxA IP", firmware 42.259) and **Comfort 550HX** handsets.

## How it works

```
Home Assistant template sensor ──► this container ──► Gigaset base ──► handset screensaver
(sensor.gigaset_ticker)            (/info/request.do)   (polls ~every 60 s per handset)
```

- The base station fetches `http://info.gigaset.net/info/request.do?...` over plain HTTP. A DNS rewrite points that name to this container.
- The container answers with a small XHTML Mobile page: the date and time as the title, then the weather (Open-Meteo, no API key), then up to `MAX_STATUS_LINES` lines from Home Assistant.
- **All logic stays in Home Assistant.** The container reads only the state of one sensor and splits it on `|`. An empty state means no status lines. If Home Assistant cannot be reached, the handset just shows the weather.
- The status lines are a **state, not a message stream**. A line is shown while the condition holds and disappears by itself. There is nothing to dismiss on the handset.

## What the 550HX screensaver can show

Measured with a test page (`TEST_PAGE=1`) on a Comfort 550HX. Other handsets may behave differently.

| | Result |
|---|---|
| Layout | Title line (from `<title>`, underlined), then about **7 lines** |
| Line length | About **16 characters**. Longer lines are **cut off with "…"** and do not wrap |
| `text-align:center` | works |
| Bold | **not shown**. `font-weight` is ignored, and a `<p>` containing `<b>` is not shown at all |
| `°`, `,`, `+`, `:` | work |
| Images, font sizes, headings | do not work |
| Refresh | the base follows `<meta name="expires">` (60 s) and polls once per handset that has Info Services as its screensaver |
| `tz` parameter | the base sends `tz=0`, so the server uses its own time zone (`TZ_NAME`) |

**The display backlight must stay on**, otherwise the screen goes dark and nothing is visible. You can set that on the handset.

## Setup

### 1. Container

```sh
cp example.env .env        # fill in LAT, LON, HA_URL and HA_TOKEN
docker compose up -d
curl http://localhost:8100/info/request.do
```

`docker-compose.yml` pulls the image `ghcr.io/piair/gigaset-info:latest`, which GitHub Actions builds on every push to `main`. The image runs as an unprivileged user, includes a health check, and uses about 45 MB of memory. The compose file limits it to 128 MB. To update: `docker compose pull && docker compose up -d`.

To build it yourself instead: `docker build -t gigaset-info .`

### 2. Network

1. **DNS:** rewrite `info.gigaset.net` to the IP of the Docker host, for example in AdGuard Home or Pi-hole.
2. **Port 80:** the base always uses port 80. Either publish the container on port 80, or use a reverse proxy (e.g. Nginx Proxy Manager) with a proxy host `info.gigaset.net` that is **HTTP only** (no SSL, no forced HTTPS) and points to the container port.
3. Make sure the base station uses that DNS server.

### 3. Gigaset base and handsets

- Base web UI: *Settings → Info Services → Activate Info Services = Yes*.
- Each handset: set the screensaver to *Info Services* and keep the display backlight on.

### 4. Home Assistant

Create a Home Assistant user without admin rights, for example `gigaset-info`, and a **long-lived access token** for it. Put the token in `.env` as `HA_TOKEN`, and the Home Assistant address as `HA_URL`.

Then create a template sensor `sensor.gigaset_ticker` whose state is the text for the handset, with lines separated by ` | `. Keep **each line at 16 characters or fewer**. Example:

```yaml
template:
  - sensor:
      - name: "Gigaset ticker"
        unique_id: gigaset_ticker
        state: >
          {% set items = [] %}
          {% if is_state('sensor.washing_machine_state', 'running') %}
            {% set items = items + ['Was loopt'] %}
          {% elif now().timestamp() - as_timestamp(states('input_datetime.washing_machine_done_since'), 0) < 15 * 60 %}
            {% set items = items + ['Was klaar'] %}
          {% endif %}
          {% if is_state('sensor.dishwasher_state', 'running') %}
            {% set items = items + ['Vaatwas loopt'] %}
          {% endif %}
          {{ items | join(' | ') }}
```

In our own setup the appliance states come from the [WashData](https://github.com/3dg1luk43/ha_washdata) integration (power-based cycle detection). An automation fills `input_datetime.<appliance>_done_since` when a cycle has finished, so "done" disappears by itself after 15 minutes. We do not show remaining time, because program detection was right only about half of the time. "Running" and "done" depend only on power and are reliable.

To test the layout before Home Assistant is set up, use `DEMO_LINES`, for example `DEMO_LINES="Was klaar 14:32|Vaatwas klaar"`. **`DEMO_LINES` takes precedence over Home Assistant**, so remove it afterwards.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `LAT`, `LON` | *(required)* | Location for the weather forecast |
| `TZ_NAME` | `Europe/Amsterdam` | Time zone for the date, time and forecast |
| `WEATHER_TTL` | `1800` | Seconds to cache the weather |
| `EXPIRES` | `60` | Refresh interval sent to the base, in seconds |
| `DEGREE_SIGN` | `°` | Set to empty if your handset cannot show `°` |
| `HA_URL` | *(empty)* | e.g. `http://192.168.1.10:8123`. Empty = no Home Assistant |
| `HA_TOKEN` | *(empty)* | Long-lived access token |
| `HA_ENTITY` | `sensor.gigaset_ticker` | Sensor whose state holds the status lines |
| `HA_SEPARATOR` | `\|` | Line separator in that state |
| `HA_TTL` | `20` | Seconds to cache the Home Assistant state |
| `HA_HANDSETS` | *(empty)* | Comma-separated `handsetid`s that show status lines. Empty = all |
| `MAX_STATUS_LINES` | `3` | Maximum number of status lines. When there are status lines, the min/max temperature line is dropped to make room |
| `DEMO_LINES` | *(empty)* | Fixed status lines for testing. Overrides Home Assistant |
| `TEST_PAGE` | *(empty)* | `1` = show two diagnostic pages, alternating every minute |

Every page sent to a handset is written to the container log, together with the `handsetid`. That is the easiest way to see what a handset actually received.

## Credits

- Based on [git-moiseev/gigaset-info](https://github.com/git-moiseev/gigaset-info) (Flask app with Open-Meteo weather). This project adds the Dutch layout, the rain line, the time zone handling and the Home Assistant status lines.
- Weather data: [Open-Meteo](https://open-meteo.com/).
- Protocol: [Interactive Info Center XHTML Gigaset Profile 2.0](https://gse.gigaset.com/fileadmin/gigaset/extracted_files/import/XHTML_Gigaset_Profile.pdf).

### See also

- [swenske/gigaset-directory](https://github.com/swenske/gigaset-directory): a self-hosted online phonebook for Gigaset IP bases. It replaces another discontinued Gigaset.net service and works well alongside this project.
- [uneubauer/Gigaset-InfoDienst](https://github.com/uneubauer/Gigaset-InfoDienst) and [tvogel/local-gigaset-info-center](https://github.com/tvogel/local-gigaset-info-center): other Info Services replacements (weather only).

## License

No license yet. This project builds on [git-moiseev/gigaset-info](https://github.com/git-moiseev/gigaset-info), which has no license at the moment. We are asking its author about that. Once that is settled, this project will get a matching license.
