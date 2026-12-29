# Changelog

## 0.3.6 (2026-12-29)

- Remote start and Reserve no longer fill in a value the washer did not report. If the sub mode (`00F1`, わたし流プラス courses) or the
  detergent / softener dispenser mode (`0132` / `0133`) is missing from the washer's answer, nothing is sent and the reason is shown.
  Earlier versions sent "no sub mode" or "use the washer's setting" instead, which could change what was set on the washer.
- Both are also refused when the door state (`00B0`) could not be read, on models that report it. Earlier versions only refused an open door.

## 0.3.5 (2026-12-29)

- Remote control: pause, stop and resume are removed on all models. The official app does not send them; the only washer tested
  (NA-VX9800L) refused pause and stop, and resume could not be tested. Pause and stop buttons created by earlier versions are removed
  from the entity registry; remove them from your dashboards and automations if you used them.
- **Remote start** while the washer is paused sends nothing and shows the reason; resume on the washer. Start, Reserve and
  Cancel reservation are unchanged.

## 0.3.4 (2026-12-23)

Includes 0.3.3, which was not released separately.

- Login: rotated tokens are saved as soon as they are received and refreshed one at a time, so a restart or a parallel request no
  longer loses the login. A rejected refresh token starts the re-login, also when it is found by a button.
- Login dialog: a connection failure is explained and can be retried (it used to end in "unknown error"); a pasted URL from another
  login attempt is refused.
- Remote control: start, resume and reservation are sent only when the washer itself could be read, not from Panasonic's cached
  values. Resume also checks the door and the remote permission, cancel reservation the permission. Commands are sent one at a time,
  a second start or reservation is blocked for 15 seconds, and a connection that breaks after sending is reported as "result unknown".
  The commands themselves are unchanged. These new checks have not yet been exercised on a real washer.
- Fewer forced reads: at most 20 in a row at the end of a stage, and none while paused or during nanoe tub cleaning (they repeated
  every 30 seconds for the whole time).
- An incomplete answer from Panasonic counts as a failed update instead of a wrong state; a finished fluffy keep no longer comes
  back; the predicted remaining time stops while paused; remote courses are kept when only the course information cannot be read.
- Removed the development service `fetch_model_profiles`.
- Removing the integration also removes its stored model table.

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
