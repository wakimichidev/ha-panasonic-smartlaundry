# Changelog

## 0.3.2 (2026-12-17)

- Packaging for the HACS default store: `country: JP` in `hacs.json`, `categories` in the manifest, HACS validation without ignored checks.
  No change to the integration's behaviour.

## 0.3.1 (2026-12-17)

- Remote control tested on NA-VX9800L: finish-time reservation, cancel reservation and start (with course) work; pause and stop are
  refused by the washer (HTTP 400 `L3E11-018-1302`). On NA-VX9800 the pause and stop buttons are no longer created, and the ones made
  by 0.3.0 are removed from the entity registry. Other models keep them (untested).
- New state `reserved` (phase 0x13, reservation waiting), which was `unknown`.

## 0.3.0 (2026-12-17) — first public release

- Model tables (readable and writable properties, value names, courses, remote courses and their minimum times) are built at
  start-up from Panasonic's model information (`device/info`) and course information (`laundry/command`), stored in Home Assistant,
  and fall back to the stored copy, the bundled NA-VX9800 table, then a minimal table (remote control off).
- Tested with the model information of all 60 models in the app's list (`tests/test_all_models.py`).
- Display names: the integration's own names where the model's server name means the same as on NA-VX9800, the model's name otherwise.
- New phase values from other models: 20–28 (pre-wash, steam, forced air cooling, auto drum drying, firmware update, data download).
- Remote control: start (with course; resumes when paused), pause, stop, finish-time reservation, cancel reservation. Buttons are
  available only while the washer's 遠隔 lamp is lit. Not yet tested on a real washer.
- Sensors: filter cleaning alert, door, abnormal, error code, detergent/softener tank low, child lock, reservation, transition,
  firmware; course settings and dispenser settings as attributes.
- Fixes found while checking against the app and the server's tables: the course is `0x00D0` (not `0x00E5`, the wash time); the
  remaining time is chosen by course type (`0x00ED` / `0x00DB` / `0x00DC`); hours in time values are hexadecimal; `0x00B0` is the door.
- Login: the whole `callback?code=...` URL can be pasted.
- Service `fetch_model_profiles` (development tool) and an original icon.

Versions before 0.3.0 were private.
