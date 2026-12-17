# Panasonic SmartLaundry (スマホで洗濯) for Home Assistant

**English** | [日本語](README.ja.md)

[![Validate](https://github.com/wakimichidev/ha-panasonic-smartlaundry/actions/workflows/validate.yml/badge.svg)](https://github.com/wakimichidev/ha-panasonic-smartlaundry/actions/workflows/validate.yml)
[![Tests](https://github.com/wakimichidev/ha-panasonic-smartlaundry/actions/workflows/tests.yml/badge.svg)](https://github.com/wakimichidev/ha-panasonic-smartlaundry/actions/workflows/tests.yml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

An **unofficial** [Home Assistant](https://www.home-assistant.io/) custom integration for Panasonic washers and washer-dryers that are
registered in the Japanese **「スマホで洗濯」 (Smartphone Laundry)** app. It reads the washer's state from Panasonic's cloud — phase,
course, remaining time, door, filter-cleaning alert, detergent tanks, error codes — and can send the same remote commands as the app.

> [!WARNING]
> **Unofficial.** This project is not made, endorsed or supported by Panasonic. It talks to the same cloud API as the official app,
> which was worked out by reading the app and its traffic. Panasonic can change or block it at any time, and using it may be against
> the terms of the service. Use it at your own risk, with your own account and your own appliance only.

## Features

- 🧺 Washer state that the app shows: phase (washing, rinsing, spinning, drying, fluffy keep …), course, remaining time
- 🔔 **Dryer filter cleaning alert** as a binary sensor (the app shows it as 「フィルター掃除のお知らせ」)
- 🚪 Door, child lock, reservation, error code (U11 / H21 / F01 style), detergent and softener tanks
- ▶️ Remote start / finish-time reservation / cancel reservation (only while the washer's **遠隔 (remote)** button is lit; see [Remote control](#remote-control))
- 🗂️ **Model tables are built from Panasonic's own model information** at start-up, so the integration follows your model's
  properties, course names and settable items instead of hard-coding one machine. Tested against the model information of all 60
  models in the app's list.
- ⏱️ Polls every 5 minutes when idle, 3 minutes while running, 30 seconds while a course is selected and near the end of each stage

## Supported models

Every model in the app's model list (142 product numbers, 60 models, as of December 2026). **Only NA-VX9800L has been used with a
real washer**; the others are covered by tests with their model information, not by real machines. Reports are welcome — please open
an issue with your product number.

| Type | Models |
|---|---|
| Drum (GUI) | NA-VX9800, VX9900, VX900A, VX900B, LX129A–F |
| Drum (LCD) | NA-VG1200–VG2900, LX127A–F, SD10UA, SD10UB, SLX12F |
| Top-load | NA-FA8K–FA12V (all generations), F8AKE–F10AKE, FW10K1, FW10K2 |

## Installation

### HACS (custom repository)

1. HACS → ⋮ (top-right) → **Custom repositories**
2. Add `https://github.com/wakimichidev/ha-panasonic-smartlaundry` with type **Integration**
3. Install **Panasonic SmartLaundry (スマホで洗濯)**, then restart Home Assistant

### Manual

Copy `custom_components/panasonic_washer/` into your Home Assistant `config/custom_components/` directory and restart.

Requires Home Assistant 2024.4 or newer.

## Setup (login)

The app's login only accepts the app's own redirect address, so one step is manual and needs a **desktop Chrome** (or another
Chromium browser). The washer must already be registered in the 「スマホで洗濯」 app.

1. Settings → Devices & services → **Add integration** → **Panasonic SmartLaundry**. Keep the dialog open — it shows an **Authorize URL**.
2. Open the URL in Chrome. Press F12 → **Network** tab → tick **Preserve log**, and set the filter to **All**.
3. Sign in with your CLUB Panasonic **email address** and password (pass reCAPTCHA as usual).
4. The page then keeps spinning or shows an error. This is expected.
5. At the bottom of the Network list, find the red row `callback?code=...` with status **(canceled)**. Right-click → Copy → **Copy URL**.
6. Paste the URL into the dialog (the integration takes the code out of it) and submit **within about a minute** — the code expires quickly.

Your password is typed only into Panasonic's page. Home Assistant stores the access and refresh tokens in the config entry.
If the login expires, Home Assistant asks you to log in again with the same steps.

> [!IMPORTANT]
> Do not use the same login (refresh token) in another script or integration at the same time. Panasonic rotates the refresh token
> on every refresh, so two users of one token log each other out.

## Entities

One device per washer. Entity IDs follow the washer's name (for example `sensor.washer_phase`). Entities for properties your model
does not have are not created.

| Entity | Description |
|---|---|
| `sensor` State | `power_off` / `course_selected` / `running` / `fluffy_keep` / `filter_alarm` / `reserved` / `unknown` |
| `sensor` Phase | what the washer is doing now, in the app's words (洗い中, すすぎ中, 乾燥中, ふんわりキープ中, フィルター掃除のお知らせ …) |
| `sensor` Course | the selected course, e.g. 「洗濯〜乾燥 おまかせ」; course settings (times, rinses, nanoe …) as attributes |
| `sensor` Remaining time | minutes until the run finishes |
| `sensor` Current phase remaining / (predicted) | minutes left in the current stage; the predicted one counts down between polls |
| `sensor` Transition | the run's stage as the app uses it (運転中・洗い, 運転終了・ふんわりキープ完了 …) |
| `sensor` Detergent / Softener | brand and type in the automatic dispenser; mode and amount as attributes |
| `sensor` Error code | `なし` or the code shown on the washer (U11, H21, F01 …) |
| `sensor` Firmware, Last polled at | diagnostics |
| `binary_sensor` Running | on while running or in fluffy keep |
| `binary_sensor` Filter alarm | on while the washer asks for the **dryer filter** to be cleaned |
| `binary_sensor` Door open | door state — **only known while the washer is switched on** |
| `binary_sensor` Remote operation enabled | on while the washer's 遠隔 lamp is lit |
| `binary_sensor` Abnormal, Child lock, Reservation | as named |
| `binary_sensor` Detergent low / Softener low | dispenser tank level (drum models; top-load models do not report it) |
| `button` Refresh now | reads fresh values from the washer |
| `button` Remote start, Reserve, Cancel reservation (pause / stop on models other than NA-VX9800) | remote commands (see below) |
| `select` Remote course | the course to send with Remote start / Reserve (defaults to the course selected on the washer) |
| `time` Reservation finish time | when a reserved run should be **finished** |

A dashboard card example (needs [button-card](https://github.com/custom-cards/button-card)) is in [docs/dashboard_card.yaml](docs/dashboard_card.yaml).

## Remote control

> [!NOTE]
> **Tested on NA-VX9800L (2026-12-17):** finish-time reservation, cancel reservation and start (with course) work.
> **Pause and stop are refused** by the washer (HTTP 400 `L3E11-018-1302`), before and while running; the official app does not offer
> them either. On NA-VX9800 those two buttons are therefore not created (0.3.1). Other models still get them, untested.
> Details: [docs/device_spec.md](docs/device_spec.md), 10.5.

- The washer accepts commands only while its **遠隔 (remote) button** has been pressed and the lamp is lit. The remote buttons are
  unavailable otherwise. Someone has to load the drum and close the door — the lamp is the physical safety gate.
- Before sending, the integration reads the washer again and refuses (without sending) unless it is switched on, the door is closed,
  remote operation is permitted and a course is selected.
- **Remote start** sends the course from **Remote course** together with the start, like the app. While paused (from the washer), it resumes.
- Stopping on the washer turns remote operation off; press the **遠隔** button again to use the remote buttons.
- **Reserve** sends a finish-time reservation. The finish time must be at least the course's minimum time from now (10-minute steps)
  and within 24 hours. If the time of day has already passed, the next day is used.
- If the washer refuses, the reason is shown and nothing is retried.
- Another project's real-machine record ([1404423/ha-panasonic-laundry](https://github.com/1404423/ha-panasonic-laundry)) shows that a
  plain start of the course selected on the washer works, while a reservation with **a different course** was refused. Keep the course
  in **Remote course** the same as on the washer for the first try.
- Remote courses and settable times come from Panasonic's course information, which is only returned for **your registered product
  number**. There is no remote power on/off.

## How model support works

At start-up the integration fetches your model's information (`device/info`) and course information (`laundry/command`) from
Panasonic and stores it in Home Assistant (`.storage/panasonic_washer.profile.<entry_id>`). If that fails it uses the stored copy, then
the bundled NA-VX9800 table, then a minimal common table (remote control disabled). The display names are the integration's own
Japanese names where your model's server name means the same as on NA-VX9800, and your model's server name otherwise.

The service `panasonic_washer.fetch_model_profiles` fetches the model information of other models from the list into
`/config/panasonic_washer_profiles/` (read only, two seconds apart). It is a tool for development; you do not need it for normal use.

## Limitations

- **One washer per Panasonic account.** Setting up the same account twice would make the two entries fight over the refresh token.
- The door state freezes at "closed" while the washer is switched off; opening the door after a finished run is not visible.
- Forced reads (`Refresh now`, end of a stage) often fail with HTTP 400 `L2E06-018-1306`; the integration then uses Panasonic's cached
  status. The official app sees the same.
- Phase values 20 (firmware update) and 28 (data download) are shown by name, but the state is `unknown`.
- Pause and stop cannot be done remotely on NA-VX9800 (see [Remote control](#remote-control)).

## Documentation

- [docs/device_spec.md](docs/device_spec.md) — meaning of every value, the state rules, the remote-control requests, the 60-model survey (Japanese)
- [CHANGELOG.md](CHANGELOG.md)

## Development

```
python3 tests/run_all.py
```

The tests replace Home Assistant with small stand-ins and need no extra packages. `tests/test_all_models.py` runs every model's
information (`tests/fixtures_model_infos_20261217.json.gz`) through the integration.

## Related projects

- [1404423/ha-panasonic-laundry](https://github.com/1404423/ha-panasonic-laundry) — another integration for the same app (in the HACS
  default store). Status, reservation from the washer's course history and start; tested on NA-LX127C.
- [obynio/panasonic-smart-laundry](https://github.com/obynio/panasonic-smart-laundry) — read-only, on hold since a captcha was added to the login.

## License

[MIT](LICENSE). Panasonic, 「スマホで洗濯」 and the product names are trademarks of their respective owners. This project is not affiliated
with Panasonic.
