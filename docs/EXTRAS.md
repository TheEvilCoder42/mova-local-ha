# mova-local: app extras and voice (clean-room spec)

Scope: features a user of the reference add-on relies on today and that mova-local does not have yet:
1. HTTP extras endpoints called by Home Assistant packages (§3).
2. Discovery entities: buttons, a select and sensors (§4).
3. Local voice packs (§5).
4. Speaking through the robot and a push-to-talk assistant (§6).

Conventions, evidence tags and placeholders: see `PROTOCOL.md` §0. In this file:
- `[observed]` means seen in the reference add-on or in its Home Assistant consumers (packages, dashboard panel).
- `[inferred]` means a decision or reasoning of this spec.
- Extra placeholders: `<ADDON_HOST>` is the hostname of the mova-local add-on on the Supervisor network. `<P>` is the entity id prefix, the slug of the discovery device name (§4.1). `<HUB>` is the hub base URL (§6.2).

This spec only describes behaviour. Reuse the existing modules for everything they already do: `robot.call` (every robot command, through the guard), `guard.py`, `camera.py` (session, PIN unlock, viewer counting, keep-alive), `discovery.py` (HA MQTT client, availability, DID handling), `uploads.py`, `store.py`, `frames.py`, `tables.py`, `httpd.py`.

## 1. Facts this spec relies on

| Fact | Id or value | Evidence |
|---|---|---|
| "ME" map edit command | action 6/2, `in:[{"piid":4,"value":"<compact JSON>"}]` | [observed] |
| "CLEAN" command | action 4/1, `in:[{"piid":1,"value":<work mode int>},{"piid":10,"value":"<compact JSON>"}]` | [observed] |
| Play the test sound | action 7/2, `in: []` (table name `play_sound`) | [observed] |
| Delete a schedule | action 8/1, `in:[{"piid":3,"value":"<id as decimal string>"}]` | [observed] |
| Schedule list | property 8.2, string | [observed] |
| Second clean status | property 27.8 | [observed] |
| Extra area status, result | properties 27.10, 27.11 | [observed] |
| Voice pack id, change status, change | properties 7.2, 7.3, 7.4 | table; use in §5 is [observed] for 7.4, [inferred] for 7.2 and 7.3 |
| Robot state | property 2.1, enum `State` in `tables.py` (§1.1) | [observed] |
| Camera intercom | action 10001/1 piid 1, `operType` `intercom` (§6.3) | [observed] |

None of these is siid 99. The guard needs no change (§2.4).

### 1.1 Docked
"Docked" in this spec means state 2.1 is one of `CHARGING` (6), `DRYING` (8), `CHARGING_COMPLETED` (13), `SMART_CHARGING` (24) `DUST_BAG_DRYING` (35) or `DUST_BAG_DRYING_PAUSED` (36) of the `State` enum in `mova_local/tables.py` (upstream `DreameVacuumState`). 6, 8, 13 and 35 were read on the robot while it sat on the dock with no task open [observed, fw 4.3.9]; 24 and 36 are [inferred]. The station dries for hours after every clean, so excluding 8 and 35 would block mop again in practice.
- Not docked for this purpose, although the robot is on the dock: `WASHING` (9), `WASHING_PAUSED` (21), `AUTO_EMPTYING` (22) and any other value. A wash can run while a cleaning task is still open, and resuming then restarts the clean [observed].
- `tables.py` also has `StateOld` (upstream `DreameVacuumStateOld`), where `SMART_CHARGING` is 26. That legacy enum does not apply to this robot [inferred: RULES §3.3 and every other 2.1 use in this repo read `State`].
- Before a robot write gated on docked (mop again 4/1, voice 7.4), read 2.1 fresh from the robot and use that value; a failed read means not docked [inferred: a cached value can be stale after a Wi-Fi drop]. Elsewhere the cached 2.1 is enough. Unknown means not docked.

## 2. Security

### 2.1 New HTTP endpoints on the web port
Endpoints: `/api/extras/*`, `/api/say`, `/api/assistant`, `/api/talk`, `/api/listen`.
- POST only. Any other method returns 405 with `Allow: POST` [inferred].
- `Content-Type` must be `application/json`, else 415 (same check as `/api/command`) [inferred]. The HA consumers already send it [observed].
- Body size: the existing httpd limit applies; an oversize body gets 413 as httpd answers today [inferred].
- Each endpoint parses the raw body itself. `httpd`'s `req.json()` turns any non-object into `{}`, which would hide bad input. Invalid JSON or a JSON value that is not an object → 400 [inferred]. Unknown keys are refused with 400 [observed].
- Peer allowlist: `127.0.0.1`, `::1`, `172.30.32.2` (Supervisor ingress) and `172.30.32.1` (HA core, where `rest_command` calls come from). Normalise IPv4-mapped IPv6 first. Every other peer gets 403 before the body is read [inferred].
  - Accepted risk: `172.30.32.1` is the gateway of the Supervisor bridge network. Any add-on that runs with host networking also reaches the web port from that address [inferred].
- `/api/command` keeps its current allowlist. HA core is not added there.
- The web port stays unpublished (ingress and the Supervisor network only), as in `addon/config.yaml` today.
- The ingress prefix is stripped before routing, as today.

### 2.2 Robot-facing file route
- The voice-pack route (§5.1) answers only the configured `device_ip`. Everyone else gets 403.
- With `device_ip` empty, the route is off: every request gets 403 and one warning is logged. This differs from the upload server, which warns and accepts; serving files is not needed to keep the robot working [inferred].

### 2.3 Robot calls
- Every robot command in this spec goes through `robot.call`, so the guard sees it (R1-R5, R12).
- Nothing here reads or writes siid 99. The reference does, and those features are not ported (§10).
- "Pair base station" writes property 99.28. It is not ported, because R12 denies every siid 99 write [observed in the reference].

### 2.4 Guard
No guard change. Every call in this spec already passes the current guard: 6/2, 4/1, 7/2 and 8/1 actions with scalar `in` values, and `set_properties` on 8.2 and 7.4 with string values [inferred: checked against `guard.py`].

### 2.5 Robot payloads in logs
The add-on never logs robot payload values. Today it logs keys, counts and short numbers only (`robot.py`); new code keeps that rule. This covers schedule strings (8.2), I-frame tails, voice-pack values and anything the robot returns [inferred].

### 2.6 Home Assistant API access
- mova-local has no HA token today. Add `homeassistant_api: true` to `addon/config.yaml` (with slice 4). The Supervisor then provides `SUPERVISOR_TOKEN` in the environment.
- Call HA core through `http://supervisor/core/api/...` with header `Authorization: Bearer <token>` [observed].
- The token is never logged, never put in a response and never written to disk [inferred].
- The base URL and the token are injected into the module, so tests use a local fake server [inferred].

### 2.7 Values that end up in URLs or processes
- Entity ids from request bodies go into URL paths (`/api/stt/<id>`). Accept only `^(stt|conversation|tts)\.[a-z0-9_]{1,64}$`, with the domain checked per field [inferred].
- The TTS `path` returned by HA is fetched only if it matches `^/api/tts_proxy/[A-Za-z0-9_.-]{1,200}$` [inferred].
- ffmpeg is started with an argument list, never a shell (R5). Each run has a timeout of 60 s and is killed when it expires. Its input is capped at 10 MB [inferred].
- Error texts in responses are capped at 200 characters and never contain the token or request headers [inferred].

## 3. Extras HTTP endpoints

All are `POST` on the web port, under `/api/extras/`. The HA extras package calls them with `rest_command`, timeout 20 s, and treats any status other than 200 as a failure, which it writes to the HA log with the response body [observed].

### 3.1 Responses
- Success: `200 {"ok": true, "result": <robot result>, ...}` [observed].
- Bad input: `400 {"ok": false, "error": "<text>"}` [observed].
- Wrong robot state, schedule list unreadable, entry not editable, or too many schedules: `409 {"ok": false, "error": "<text>"}` [observed].
- Robot refused (non-zero `code` in the result or in any item): `502 {"ok": false, "error": "<text>", "result": <robot result>}` [observed].
- Guard denied 403, robot offline 503, no reply 504: reuse the mapping of `/api/command` [inferred]. The consumers only test "not 200", so these codes are safe.
- Integers are JSON integers. Booleans are never accepted as integers [observed].

### 3.2 `POST /api/extras/add_zone`
Adds rectangles to the clean that is running now.
- Body: `{"zones": [[x1, y1, x2, y2], ...]}`, exactly this key [observed].
- Validation [observed]:
  - 1 to 5 rectangles;
  - each rectangle has 4 integers with absolute value at most 99999;
  - `x1 < x2` and `y1 < y2`.
- Precondition: the cached state 2.1 is `SWEEPING`, `MOPPING` or `SWEEPING_AND_MOPPING`. Otherwise 409, naming the state [observed]. Paused counts as not running; the reference marks this as a shortcut [observed].
- Robot: 6/2 with `{"addclean": [[x1,y1,x2,y2], ...]}` [observed].
- Coordinates are robot map coordinates in mm [observed].

### 3.3 `POST /api/extras/obstacle_ignore`
- Body: `{"x": int, "y": int, "type": int, "ignore": bool}`, exactly these keys [observed].
- Validation: `x` and `y` in -99999..99999, `type` in 0..99999 [observed].
- Robot: 6/2 with `{"obstacleignore": [x, y, type, 1 if ignore else 0]}` [observed].
- `x`, `y` and `type` come from the obstacle record of the map. `ignore: false` shows the obstacle again [observed].
- No state precondition [observed].

### 3.4 Schedule entry format (property 8.2)
8.2 holds all schedules in one string [observed]:
- Entries are separated by `;`. Trim spaces and ignore empty entries.
- A missing 8.2 means "unknown". An empty string means "no schedules".
- One entry has nine `-`-separated fields: `id-enable-HH:MM-week-loop-mapId-mode-mop-area`.
- Split at most 8 times: zone coordinates in `area` can be negative, so the rest of the string stays in `area`.

| Field | Meaning |
|---|---|
| id | integer |
| enable | `0` off, `1` or `2` on, `3` = entry invalid (do not edit) |
| HH:MM | start time, 24 h |
| week | 7 characters `0`/`1`; index 0 = Sunday … 6 = Saturday |
| loop | `0` when week is `0000000` (one-shot), else `1` |
| mapId | the selected map's id in room, shortcut and CleanGenius entries this add-on writes (§3.6); `0` in whole-house and zone entries |
| mode | whole-house: water level (read as `mode & 63`) |
| mop | 32-bit packed integer, below |
| area | `0` or empty = whole house; `D:<JSON list of rectangles>` = zones; comma list of room codes = rooms (or room ids, for CleanGenius) |

`mop` bit layout, least significant bit first [observed]:

| Bits | Width | Field |
|---|---|---|
| 0-3 | 4 | route (whole house) or smart clean mode (CleanGenius) |
| 4-7 | 4 | custom mode: clean type 1-4 (whole house); 9 or 10 = CleanGenius, turbidity = value − 8 |
| 8-21 | 14 | quick command id (0 = none) |
| 22-23 | 2 | mop effect |
| 24-27 | 4 | suction |
| 28-30 | 3 | times (passes) |
| 31 | 1 | mop temperature |

Room code layout (one per room in `area`), least significant bit first [observed]:

| Bits | Width | Field |
|---|---|---|
| 0-7 | 8 | room id |
| 8-10 | 3 | times |
| 11 | 1 | mop temperature |
| 12-15 | 4 | route |
| 16-19 | 4 | suction |
| 20-23 | 4 | clean type (room numbering, below) |
| 24-25 | 2 | mop effect |
| 26-31 | 6 | water level |

Names [observed]:
- Suction: 0 Quiet, 1 Standard, 2 Turbo, 3 Max.
- Route: 1 Standard, 2 Intensive, 3 Deep, 4 Quick.
- Whole-house clean type: 1 vacuum, 2 vacuum_and_mop, 3 mop, 4 mop_after_vacuum.
- Room clean type: 0 vacuum, 1 mop, 2 vacuum_and_mop, 3 mop_after_vacuum.
- A number without a name stays a number.

Decoding one entry, first match wins [observed]:
1. `area` starts with `D:` → type `zones`.
2. Custom mode (bits 4-7 of `mop`) is 9 or 10 → type `cleangenius` (room ids = each `area` item & 255, none if `area` is empty or `0`).
3. Quick command id ≠ 0 → type `quick`.
4. `area` is not empty and not `0` → type `rooms`, each code decoded with the room table.
5. Otherwise → type `whole-house`.
6. Anything that does not parse → type `unknown`.

Decoded entry as JSON (sensor attribute, §4.6), key names fixed by this spec [inferred]:

| Key | Value |
|---|---|
| `id` | integer |
| `enabled` | boolean: enable field is 1 or 2 |
| `enable` | integer, the raw enable field |
| `time` | `"HH:MM"` |
| `days` | list of integers 0..6, 0 = Sunday (same form as the request body, §3.6) |
| `once` | boolean: loop field is 0 |
| `map_id` | integer |
| `type` | `whole-house`, `rooms`, `zones`, `cleangenius`, `quick` or `unknown` |
| `settings` | object, by type, below |
| `raw` | the entry string; only for type `unknown` |

`settings` by type:
- `whole-house`: `suction`, `route`, `clean_type` (names), `times`, `water` (`mode & 63`), `mop_effect`, `mop_temp`.
- `rooms`: `rooms`, a list of `{"room", "times", "route", "suction", "clean_type", "mop_effect", "water", "mop_temp"}`.
- `zones`: `zones`, the list of rectangles parsed from the JSON after `D:`.
- `cleangenius`: `turbidity`, `smart_clean_mode`, `rooms` (list of room ids).
- `quick`: `command_id`.
- `unknown`: `{}`.

Encoding, whole house [observed]:
- `mapId` 0, `mode` = water, `area` `0`.
- `mop` = route | clean type << 4 | quick 0 | mop effect 3 << 22 | suction << 24 | times << 28 | temperature 0.
- Mop effect is always 3 on this model [observed].

Encoding, rooms and zones (PHASE2 §A9, slice F9):
- `mapId` 0, `mode` 0, `mop` 0 [inferred: as the decode vectors; the robot's own form for these two fields is unpinned until a written entry is read back live].
- rooms: `area` = the room codes, `,`-separated, one per room (the room code layout above, mop effect 3, temperature 0).
- zones: `area` = `D:` and the rectangles as compact JSON, `[[x1,y1,x2,y2],...]`, 1 to 5 of them.

Test vectors, confirmed by running the reference encoder [observed]:

| Request (id assigned) | Entry string |
|---|---|
| id 1, 08:30, days [1,2,3,4,5], enabled, suction 1, route 1, water 20, clean_type 2, times 1 | `1-1-08:30-0111110-1-0-20-297795617-0` |
| id 3, 23:05, days [], disabled, suction 3, route 4, water 32, clean_type 4, times 3 | `3-0-23:05-0000000-0-0-32-868220996-0` |
| id 10, 00:00, days [0,6], enabled, suction 0, route 2, water 1, clean_type 1, times 2 | `10-1-00:00-1000001-1-0-1-549453842-0` |

- Room code vector: room 5, times 1, route 1, suction 1, clean type 2, effect 3, water 20, temperature 0 = `1394675973`.
- Zones vector: `4-1-07:00-1111111-1-0-0-0-D:[[-100,200,300,400]]` decodes to type `zones` with one rectangle.

### 3.5 Writing schedules: lock, backup, two robot outcomes
It is unknown how the robot treats a `set_properties` 8.2 that carries one entry [observed: the reference says so]. Two outcomes are possible:
- **A. Single-entry upsert:** the robot inserts the entry, or updates the entry with the same id, and keeps the others.
- **B. Full-list replace:** the robot replaces its whole list with the value written. Writing one entry then deletes every other schedule. Under B, a correct write sends the full `;`-joined list: the fresh entries with the target entry replaced or appended.

Rules for every schedule endpoint (create, replace, enable, delete):
1. One lock covers the fresh read, the backup, the write and the read-back. A second schedule request waits for it [inferred].
2. Read 8.2 fresh from the robot. Use the value in the reply, not the cache. If it cannot be read, answer 409 [observed].
3. Save that exact string under the data folder (`schedules_before_write.<epoch-ms>.txt`, written atomically; the newest 5 are kept so a retry cannot overwrite the only good copy) before the write. Never log it [inferred].
4. Write. The write form is a single setting with two values, `single` (outcome A, what the reference sends) and `list` (outcome B). Default `single` until the live test in §12 decides; it is a code constant, not a user option [inferred].
5. Read 8.2 again and add `"ids": [<ids now present>]` to the response [observed]. A failed read-back after a create, replace or enable answers `502 {"ok": false, "error": "schedule read-back failed", "before": <saved string>}`; after a delete it leaves out `ids` and keeps the status [inferred: a silent wipe must not look like success].
6. If an id other than the one written (or deleted) has disappeared, answer `502 {"ok": false, "error": "schedules lost", "lost": [<ids>], "before": "<the saved string>", "ids": [...]}` and log the lost ids (not the string) [observed: the reference detects this; inferred: status 502 and `before`, so the HA script logs it and the user can restore].

Create and enable writes are not trusted until the live test in §12 slice 1 has passed. Delete uses action 8/1 and is not affected by A or B.

### 3.6 `POST /api/extras/schedule`
Creates a whole-house, rooms, zones, shortcut or CleanGenius schedule, or replaces the one with `id`.
- Body keys [observed]:
  - required: `time`, `days`, `enabled`, `kind`, and by kind: `house` `suction`, `route`, `water`, `clean_type`, `times`; `rooms` `rooms`; `zones` `zones`; `shortcut` `shortcut`; `cleangenius` `smart_clean_mode`, `turbidity`, `room_ids` (phase 3, not live-tested);
  - optional: `id`.
- Validation [observed]:

| Key | Rule |
|---|---|
| `id` | integer 1..9999 and present in the fresh 8.2, else 400 |
| `time` | `HH:MM`, 00:00 to 23:59 |
| `days` | list of distinct integers 0..6, 0 = Sunday; empty = once |
| `enabled` | boolean |
| `kind` | `"house"`, `"rooms"`, `"zones"`, `"shortcut"` or `"cleangenius"` |
| `rooms` | 1 to 32 objects with distinct `room` 1..255 (a room of the current map, else 409 "no map yet" or 400), `times` 1..3, `route` 1..4, `suction` 0..3, `clean_type` 0..3 (room numbering of §3.4), `water` 1..32 |
| `zones` | 1 to 5 rectangles `[x1, y1, x2, y2]`, integers of absolute value at most 99999, x1 < x2, y1 < y2 |
| `suction` | 0..3 |
| `route` | 1..4 |
| `water` | 1..32 |
| `clean_type` | 1..4 |
| `times` | 1..3 |
| `shortcut` | integer 1..9999 and present in a fresh read of 4.48 (the robot's shortcut list), else 400; no 4.48 yet: 409 |
| `smart_clean_mode` | 2 or 3 [inferred: Tasshack `types.py:807-812`; no CleanGenius schedule observed] |
| `turbidity` | 1 or 2 |
| `room_ids` | up to 32 distinct integers 1..255, each a room of the current map (as `rooms`); empty = whole house |

- Encoding (phase 3, from the vendor app, report tasks.md):
  - `shortcut`: mop = shortcut id << 8, area `0`.
  - `cleangenius`: mop = `smart_clean_mode` | (8 + `turbidity`) << 4 (turbidity 1 gives 9, 2 gives 10), area `0` or the room ids as a comma list.
- Map-id rule: `rooms`, `shortcut` and `cleangenius` entries carry the selected map's id (the `selected` entry of the last saved-map upload `/9`). While no selected map is known they answer 409 and nothing is sent. `house` and `zones` entries keep map id `0`, as before. A CleanGenius entry with area `0` also carries the map id [inferred].
- With `id`: refuse with 409 unless the existing entry decodes as the same kind (`whole-house`, `rooms`, `zones`, `quick` for `shortcut`, `cleangenius`) and its enable field is not `3`. A replace never changes the kind of an entry [inferred].
- Without `id`: refuse with 409 when 10 entries already exist. The new id = the highest existing id + 1, or 1 [observed].
- Robot: `set_properties` 8.2 with the encoded entry (§3.4), in the write form of §3.5 [observed for `single`].
- Response: as in §3.5, plus `"entry": "<entry string written>"` [observed].

### 3.7 `POST /api/extras/schedule_enable`
- Body: `{"id": int 1..9999, "enabled": bool}`, exactly these keys [observed].
- The id must be present in the fresh 8.2, else 400.
- 409 if the entry does not have nine fields, or its enable field is `3` [observed].
- Change only the enable field to `1` or `0` and keep the rest of the entry byte for byte. Write it with `set_properties` 8.2 in the write form of §3.5 [observed for `single`].
- Response: as in §3.5, plus `entry`.

### 3.8 `POST /api/extras/schedule_delete`
- Body: `{"id": int 1..9999}`, exactly this key [observed].
- The id must be present in the fresh 8.2, else 400.
- Robot: action 8/1 with piid 3 = the id as a decimal string [observed].
- Response: as in §3.5, without `entry`.

### 3.9 Shortcuts (`/api/shortcuts`, phase 3, `shortcuts.py`)
Saved multi-step cleans of the vendor app, over action 4/8 with piid 10 = compact JSON `{"cmd", "params"}` (report tasks.md; Tasshack `dreame/device.py:3785-3801, 6317-6400`). Live-tested 06/12: create, rename, pin, edit, run (4/8 path and POST /api/shortcuts/run), delete.
- `GET /api/shortcuts` (peer `ha`): one fresh 4.48 read, `{"shortcuts": [{"id", "name", "running", "pinned"}], "max": 10, "map_id"}`.
- `POST /api/shortcuts/tasks` `{"id"}` (`ha`): `GET_COMMAND_BY_ID`, the shortcut's task list.
- `POST /api/shortcuts/create` `{"name", "tasks"}` (`ha`): `EDIT_COMMAND` type 1 with the name in base64, the tasks and the selected map id. New id = the lowest free id from 32. At most 10 shortcuts; a name already used answers 409.
- `POST /api/shortcuts/edit` `{"id", "tasks"}` and `POST /api/shortcuts/rename` `{"id", "name"}` (`ha`): `EDIT_COMMAND` type 2 and type 3.
- `POST /api/shortcuts/pin` `{"id", "pin": bool}` (`ha`): the app's pin form. What the robot does with it is [unpinned]; the tasks are journaled first in case it drops them.
- `POST /api/shortcuts/delete` `{"id", "confirm": <name>, "ignore_schedules"?}`: class X, ingress only. A schedule (8.2) that runs the shortcut answers 409 with its ids unless `ignore_schedules` is true. The tasks are read and journaled first (nothing is deleted when they cannot be read), then a guard ticket of kind `shortcut` (R17) and `EDIT_COMMAND` type 4.
- Tasks: 1 to 10 steps, each a list of room items `[room or -1, suction, water 1..32, times, clean type 0..3, packed route/mop water/mop effect, mop temperature]` or zone items `[-2, suction, water, times, clean type, x0, y0, x1, y1, index, packed, mop temperature]`. Room items need the live map to check the room ids (409 without it).
- Id 25 (the app's custom clean) is never edited, renamed or deleted. Running a shortcut stays `start_shortcut` (4/1 status 25).
- Every edit shares one rate key, one per 2 s. Journal `/data/shortcut_edits.jsonl`: one line per attempted edit, written before the call, with the values before the edit, so a deleted shortcut can be created again through `create`.

### 3.10 Cruise schedules (`/api/cruise`, phase 3, `cruise.py`)
Timed camera patrols through points, property 8.5 (report tasks.md). Live-tested 06/12: create, enable, disable, delete.
- 8.5 reads as base64url of zlib-compressed JSON: a list of `{"id", "enable", "mapId", "hour", "week", "loop", "spoint", "tpoint"}`. A write is base64url of one uncompressed item; delete is action 8/2 with piid 3 = the id. Whether the robot wants `=` padding is [unpinned].
- `GET /api/cruise` (`ha`): `{"tasks", "max_tasks": 10, "max_points": 20, "map_id"}`.
- `POST /api/cruise/create` `{"time", "days", "enabled", "points": [[x, y], ...]}` (`ha`): 1 to 20 points, written as `tpoint` `[x, y, 0, 1]` with the selected map id. 409 without a selected map or with 10 tasks. New id = the highest + 1.
- `POST /api/cruise/enable` `{"id", "enabled"}` and `POST /api/cruise/delete` `{"id"}` (`ha`).
- Each write reads 8.5 before and after. A lost id, a missing written id or a deleted id still listed answers 502 with `before` (8.5 as read before, ready to restore by hand). Writes and deletes share one rate key, one per 2 s. `days` 0 = Sunday, as in 8.2 [inferred].

## 4. Discovery entities

### 4.1 Entity ids, device name and migration
- These entities join the existing discovery set (today: antiscalant sensor and reset). They are published with `discovery_set: extras`, and they share its device block, availability topic and DID rules (RULES §3) [inferred].
- Entity ids: `<component>.<P>_<suffix>`, where `<P>` is the slug of the discovery device name.
  - The consumers use `<P>` = `mova_v50`, which needs device name `MOVA V50` [observed].
  - The config default is `MOVA V50 Ultra`, so a user who keeps the consumers unchanged sets `device_name: "MOVA V50"` [inferred].
- `<P>` rule: lower-case the device name, replace every run of characters outside `a-z0-9` with `_`, trim `_` at both ends (`MOVA V50` → `mova_v50`) [inferred: matches HA's slug for these names].
- Pin each id in the discovery config with `default_entity_id`. Its value is the full entity id including the domain, for example `sensor.mova_v50_schedules`. The target HA (2026.12) supports this key [inferred, per the coordinator].
- `device_name` also feeds the device record served to the integration (HA-INTEGRATION §3.3). Changing it does not rename integration entities that already exist [inferred].
- Migration from the reference:
  1. Before the first start, remove the reference add-on's retained discovery configs and its entities from the HA entity registry.
  2. Otherwise HA keeps the old entities and gives the new ones a `_2` suffix, as happened after a DID change (RULES §3.1) [inferred for this migration].

### 4.2 Buttons
Command topic `<base>/button/<suffix>/press`, payload `press`, QoS 0. Ignore retained presses, as the antiscalant reset already does.

| Name | Entity id | Robot call | Evidence |
|---|---|---|---|
| Voice test sound | `button.<P>_voice_test_sound` | 7/2, `in: []` | id [inferred]; call [observed] |
| Find pet | `button.<P>_find_pet` | 4/1: piid 1 = `22`, piid 10 = `{"findpet":""}` | id [inferred]; call [observed] |
| Mop again (dirty areas) | `button.<P>_mop_again_dirty_areas` | §4.3 | id and call [observed] (panel) |
| Cancel mop again | `button.<P>_cancel_mop_again` | 6/2 `{"cr":0}` | id [inferred]; call [observed] |
| Skip current area | `button.<P>_skip_current_area` | 6/2 `{"skipclean":1}` | id and call [observed] (panel) |

- Each press runs in its own task. The outcome is logged in one line (code only, no payload values, §2.5), never raised [observed; code-only is inferred].
- The dashboard enables "Skip current area" from the integration's vacuum attribute `skip_area_available`, not from this add-on [observed].

### 4.3 Mop again (dirty areas)
The robot re-mops the areas it marked dirty during the last finished clean. The data comes from the JSON tail of an I-frame (frame type byte = `I`, PROTOCOL §7) [observed].

1. Precondition: the robot is docked (§1.1). Otherwise send nothing and log [inferred]. One press at a time; a press while one runs is ignored [inferred].
2. Send 6/1 with piid 2 = `{"req_type":1,"frame_type":"I","force_type":1}` [observed].
3. Take the I-frame from that reply only [inferred: the coordinator cut every other source]:
   - `out` item piid 1, an inline frame; or
   - `out` item piid 3, an object name: wait up to 15 s, checking every second, for the upload with exactly that name (no fallback, R9) [observed: the robot delivers the I-frame as a file a few seconds later; the 15 s wait is the reference's].
4. Freshness: the frame is fresh because it was requested during this press, while docked after the last clean [inferred]. Also refuse a tail whose `multime` equals the `timestamp` of the last mop again this add-on sent (kept in its own file `mop_again_multime.txt` in the data folder, not in the integration's key-value store), so the same dirty areas are never sent twice [inferred].
5. The tail is usable when it has `decmap` (itself an encoded frame) and `multime` [observed].
6. Decode `decmap` and read `CleanArea` from its JSON tail [observed].
7. Send nothing and log one line (no values) when: no frame arrived, the tail is not usable, it is not fresh, or `CleanArea` is missing, not a list or empty [observed for "not usable"; inferred for the rest]. The dashboard expects this case. It watches `sensor.<P>_second_clean_status` for 25 s after the press, and if the state has not changed, it says there was nothing to re-mop [observed].
8. Otherwise send 4/1: piid 1 = `2`, piid 10 = `{"MopAgain": <tail.dos, or 1 if absent>, "timestamp": <tail.multime>, "CleanArea": <list>}` [observed]. Then store `multime` as the last sent timestamp. The meaning of `dos` is an open question (§11).

### 4.4 Select: voice pack
See §5.2. Entity `select.<P>_voice_pack` [inferred: no consumer].

### 4.5 Sensors
State topic `<base>/sensor/<suffix>/state` (retained). Attributes on `<base>/sensor/<suffix>/attributes` as JSON (retained), declared with `json_attributes_topic` [inferred].

| Name | Entity id | State | Attributes | Source |
|---|---|---|---|---|
| Schedules | `sensor.<P>_schedules` | number of entries | `schedules`: list of decoded entries (§3.4) | 8.2 |
| Extra zone status | `sensor.<P>_extra_zone_status` | text, below | `status` (27.10), `result` (27.11) | 27.10, 27.11 |
| Second clean status | `sensor.<P>_second_clean_status` | `running` if 27.8 = 1, else `idle` | `value` (raw 27.8) | 27.8 |

Evidence: the second clean status id is [observed] (dashboard). The other ids are [inferred]. All state rules are [observed].

Extra zone status text, first match wins [observed]:
1. 27.10 = 1 → `going to extra area`; 27.10 = 2 → `cleaning extra area`.
2. 27.11 = 1 → `extra area unreachable`; 27.11 = 2 → `extra cleaning completed`.
3. Either value known → `idle`.

Sources and freshness:
- 8.2, 27.8, 27.10, 27.11, 7.2 and 7.3 are not read at connect today. Read them at connect in a separate list, not in `CORE`: `CORE` is what the unauthenticated `/api/state` shows [inferred].
- The values then follow `properties_changed` pushes through the cache. The dashboard's 25 s check (§4.3) needs 27.8 to follow pushes [observed].
- Re-read 8.2 after every schedule write (§3.5).
- A sensor function must never raise. While a value is unknown, publish no state for it, as `discovery.py` does for the antiscalant sensor [inferred].

### 4.6 Availability
- All new entities use the existing availability topic (robot online).
- The voice-pack select is only published when the catalogue lists at least one pack with a file (§5.2) [inferred].

### 4.7 Dropped
The reference also published German-named duplicates of integration sensors (for example `batterie`, `fehler`, `hauptburste`, `entkalker`). They are not ported. The HA notification package uses `sensor.<P>_entkalker`; change it (§9) [observed].

### 4.8 Tease-pet sounds (phase 3, `teasepet.py`)
Five buttons, `button.<P>_tease_pet_meow`, `_woof`, `_footsteps`, `_purring`, `_tick_tock`: action 7/2 with `in: [{"piid": 4, "value": 684..688}]` (report camera.md; guard R20 allows only these). They exist once 4.22 reads as an int.
- One sound per 5 s, checked before anything is read or sent.
- A press reads 4.22 fresh. When bit 16 (pet detection, the switch `ai_pet_detection`) is off, it first sets 4.22 to the old value with bit 16 added, as the app does. The bit stays on afterwards.
- Live-tested 06/12: all five sounds answered code 0.

### 4.9 Video fill light (phase 3, `camera.FillLight`)
Number `<P>_video_fill_light` (40..100 %) and switch `<P>_video_fill_light_auto` (on = `"101"`, off = `"40"`). Write: action 10001/3 piid 9 with the JSON string `{"session": <viewer session>, "value": "40".."101"}`, then one read of 10001.9 (report camera.md; Tasshack `device.py:6171-6182`). Guard R20 denies a missing session, so both entities are available only while a real-time viewer is open. They exist once 10001.9 has been read. Live-tested 06/12.

## 5. Voice packs

### 5.1 Robot-facing file route
- `GET /voice/<name>` and `HEAD /voice/<name>` on the upload server (plain HTTP, `upload_http_port`). That is where the reference serves it [observed].
- The upload server answers `200 "ok"` to every GET today. This route must be matched before that generic answer [inferred].
- Files live on the HA host in `/share/mova-voices`, never in the repo or the image [observed]. Add `share:ro` to `map` in `addon/config.yaml` (with slice 3). The folder path is injected into the module so tests can use a temp folder [inferred].
- Request rules [inferred unless marked]:
  - Peer must be `device_ip` (§2.2).
  - `<name>` must match `^[A-Za-z0-9_-]{1,64}\.pack$`.
  - The resolved path must stay inside the folder (symlinks resolved).
  - It must be a regular file, else 404 [observed for missing files].
  - No directory listing.
- Response: `200`, `Content-Type: application/octet-stream`, body streamed in 64 KiB chunks. The route sets `Content-Length` (the file size) in its own headers: `httpd.Stream` sends none and ends the body by closing the connection [inferred].
- Log the file name and size, never the peer address (R6) [inferred].
- The robot fetches this URL after the select writes 7.4 [observed].

### 5.2 Select: install a voice pack
- Options [observed]:
  - one per catalogue entry whose `<key>.pack` file exists in the folder;
  - label `"<key> <default display name>"`, trimmed.
  The catalogue is `catalog.json` in the same folder: the vendor's sound-package list as downloaded, `{"code":0,"data":{"voices":[...]}}`. Each voice has `id` (the key, compared upper-case), `name.default` (display name), `md5sum` and `size` (bytes); other fields are ignored [observed]. A missing or unreadable catalogue means no options and the select is not published [inferred].
- Catalogue validation: an entry is skipped (and logged by key only) unless `id` matches `^[A-Za-z0-9_-]{1,64}$`, `md5sum` is 32 hex characters and `size` is a positive integer [inferred].
- State: the option whose key equals 7.2 (voice pack id, compared upper-case), else unknown [inferred].
- On select [inferred unless marked]:
  1. Map the option back to its key. Refuse unknown options.
  2. Precondition: the robot is docked (§1.1). Otherwise log and do nothing. The reference excerpt does not show whether it checks this; it is a cautious default.
  3. Check the file: its real size and its MD5 must equal the catalogue's `size` and `md5sum`. On any mismatch, write nothing and log the key.
  4. URL = `http://<advertise_host>:<upload_http_port>/voice/<key>.pack` [inferred: host and port; observed: a URL goes into 7.4 and the route is served on the upload server].
  5. Write 7.4 with `set_properties`. The value is a compact JSON string `{"id":"<KEY>","url":"<URL>","md5":"<md5sum>","size":<size as int>}` with the fields from the catalogue entry [observed].
  6. Read 7.2 and 7.3 back after 5 s and every 10 s for up to 2 min. Success = 7.2 equals the key (upper-case). The meaning of 7.3 values is unknown: log them raw, do not decide on them. No success within 2 min → log a warning. Republish the select state either way.
- One install at a time. A second select while one is running is logged and ignored [inferred].

## 6. Speaking through the robot and the assistant

### 6.1 Prerequisites
- Real-time video configured: `rt_url` and `camera_pin` set (VIDEO §5.7). Otherwise both endpoints answer 404 [observed].
- A hub that serves `POST /talk` (§6.4). The in-repo hub (`mova_local/hub`) has only `/live.flv` and `/status`. `/talk` is a prerequisite outside this spec (§11). Until it exists, these features work only with the user's external hub.
- `ffmpeg` in the image (already present for clips).
- HA API access (§2.6).

### 6.2 Hub base URL
`<HUB>` = `rt_url` with its last path segment removed. For example, `http://<HUB_IP>:8080/live.flv` gives `http://<HUB_IP>:8080` [observed]. The hub's source-IP allowlist must include the add-on.

### 6.3 Viewer and intercom on the robot
The robot plays talk audio, and opens its microphone, only while intercom is on inside a monitor session [observed].

1. Refuse with 409 if a real-time viewer is already open, or near-live clips are running. Say and the assistant never share a session with a live viewer; talk and listen (§6.8) are the calls that do [inferred].
2. Open a viewer through the existing camera viewer counting: PIN unlock, monitor start, keep-alive every 20 s [observed]. One viewer covers the whole request; for the assistant it stays open from listening through speaking, and the keep-alive holds the session during STT and the agent [inferred].
3. Intercom start: 10001/1 piid 1 `{"operType":"intercom","operation":"start","need_record_sound":<bool>,"session":S}` [observed].
   - `need_record_sound` is `true` to listen and `false` to speak.
   - Unlike monitor start, the reference sends no token fields here [observed].
4. Do the audio work (§6.4 or §6.5).
5. Intercom end: 10001/1 piid 1 `{"operType":"intercom","operation":"end","session":S}` [observed]. The vendor stop word is `end`.
   - Sent on success, on error, on cancellation, and also when the intercom start timed out (the robot may have started anyway) [inferred].
   - Shielded from cancellation, like the viewer close [inferred].
6. Close the viewer, shielded from cancellation. The last viewer leaving sends monitor end, as today (R8).

Camera calls use the camera call timeout (10 s) [observed].

### 6.4 `POST /api/say`
Consumer: the HA say package. Its `rest_command` has a 200 s timeout and sends `message` and `engine` [observed].
- Body: `{"message": str, "engine": str?, "language": str?}` [observed].
  - `message`: trimmed, 1 to 1000 characters, else 400.
  - `engine`: a `tts.*` entity id (pattern §2.7), default `tts.piper`.
  - `language`: optional, passed to TTS as given (pattern `^[A-Za-z]{2,3}([-_][A-Za-z0-9]{2,8})?$`) [inferred].
- Flow [observed]:
  1. `POST /core/api/tts_get_url` with `{"engine_id", "message", "language"?}`. Non-200 → 502 with HA's status and the first 200 characters of its body.
  2. `GET /core<path>` with the `path` from the reply (checked, §2.7). Empty audio → 502.
  3. ffmpeg: input from stdin, output mono, 16 kHz, AAC at 48 kb/s, container FLV, to stdout. Failure or empty output → 500.
  4. Open the viewer and intercom (§6.3) with `need_record_sound: false`.
  5. `POST <HUB>/talk`, body = the whole FLV, `Content-Type: video/x-flv`. Total timeout 200 s [observed], connect timeout 5 s [inferred].
  6. Intercom end, viewer close (§6.3).
- HA requests use a total timeout of 120 s each [observed].
- Response: `{"ok": <hub answered 200>, "status": <hub status>, "hub": "<hub body, first 200 characters>"}` [observed].
- The reference answers HTTP 200 even when the hub fails. The consumer only logs non-200, so failures stayed silent. Answer 502 when the hub status is not 200 [inferred].

Hub `/talk` contract (client side):
- Request: `POST`, `Content-Type: video/x-flv`, body = one complete FLV holding the AAC 16 kHz mono audio of step 3; the client reads back the status and a text body [observed].
- No video track, the hub plays the audio to the robot through the Tencent talk channel, it answers only when playback is done, and 200 means played [inferred: the 200 s client timeout suggests a blocking call].
- How the hub sends the audio is outside this spec (§11).

### 6.5 `POST /api/assistant` (push-to-talk)
Consumer: the HA assistant package. Its `rest_command` has a 180 s timeout. The script is `mode: single` and logs status and body at info level [observed].
- Body: `{"seconds": number, "language": str, "stt": "stt.<x>", "agent": "conversation.<x>", "tts": "tts.<x>", "voice": str?}` [observed].
  - `seconds`: a JSON number, clamped to 3..15, default 6. NaN, infinity, booleans and strings → 400 [inferred: the reference converts without checking].
  - `stt`, `agent`, `tts`: required, patterns in §2.7, else 400 [observed: domain prefixes checked].
  - `language`: default `en` [inferred; the consumer always sends it], same pattern as §6.4.
  - `voice`: optional. Printable text of at most 64 characters, passed as the TTS option `voice` [observed].
- Flow [observed unless marked]:
  1. Open the viewer (§6.3), then intercom start with `need_record_sound: true`.
  2. Wait 0.8 s: the microphone opens a moment after intercom start.
  3. `GET rt_url` (the hub's FLV). Connect timeout 5 s, read timeout 10 s, total = seconds + 15 s. Non-200 → 502.
  4. Read until `seconds` have passed or 8,000,000 bytes have arrived. Then close the stream and send intercom end. The viewer stays open [inferred].
  5. ffmpeg: FLV on stdin, drop video, mono, 16 kHz, signed 16-bit WAV on stdout. Failure or under 1000 bytes → 500.
  6. Log duration, peak and RMS level of the PCM (numbers only).
  7. `POST /core/api/stt/<stt>`.
     - Body: the WAV.
     - Header `X-Speech-Content: format=wav; codec=pcm; sample_rate=16000; bit_rate=16; channel=1; language=<language>`.
     - Text = `text` if `result` is `success`, else empty. The text is used as returned, trimmed [inferred: the reference's speaker-label stripping is not ported].
  8. Empty text → `200 {"ok": true, "heard": "", "reply": ""}`.
  9. `POST /core/api/conversation/process` with `{"text", "language", "agent_id"}`.
     - Add `conversation_id` from the previous answer if that answer is under 300 s old. Keep one conversation id in memory.
     - Reply text = `response.speech.plain.speech`.
  10. Empty reply → `200 {"ok": true, "heard": <text>, "reply": ""}`.
  11. TTS as in §6.4, with `message` = the reply cut to 1000 characters, `language`, and `options: {"voice": <voice>}` when given. Then ffmpeg to FLV, intercom start with `need_record_sound: false` in the same viewer, `POST <HUB>/talk`, intercom end.
  12. Close the viewer (§6.3).
  13. Response `{"ok": <hub 200>, "heard": <text>, "reply": <reply>}`. A hub status other than 200 → 502 with the same body [inferred, as §6.4].
- HA API failures → 502 with the HA path and status [observed].
- Privacy [inferred]:
  - Audio is never written to disk. The reference kept the last recording in `/tmp`; this is not ported (PLAN §9: no stored audio by default).
  - Heard and reply text are logged at debug level only. Info logs carry lengths and timings.
  - The text does go back in the HTTP response, because the consumer logs it.

### 6.6 Concurrency and timeouts
- One audio operation at a time across `/api/say` and `/api/assistant`. A second request while one runs gets 409 at once [inferred]. HA-side, the say script is queued and the assistant script is single [observed].
- A live viewer or the clip loop being active → 409 (§6.3).
- Worst-case durations [inferred]:
  - assistant: about 15 + 15 + 3 × 120 + 200 s, so it can outlast the consumer's 180 s. Give the whole request a total of 170 s, then send intercom end, close the viewer and answer 504.
  - say: give it a total of 190 s (consumer timeout 200 s).

### 6.7 Camera PIN change (phase 3, `camera.py`, setup page section 6)
Changes a known camera PIN to a new one (report camera.md; PLAN3 §2). Live-tested 06/12 (T5). Since 0.3.2 the option `camera_pin_remove` adds, ingress only: `POST /api/setup/camera/pin_state {}` (1100; out[0].value 0 none, 2 remembered, 3 locked, else set; FEATURE 1 = "tap Dock 3 times"), `pin_remove {confirm: "REMOVE", video_off_and_pictures_deleted: true}` (verify, marker `camera_no_pin` in `setup.json`, 1103, reply "ok"), `pin_arm {armed}` (1104) and `pin_set {new_pin, new_pin_again, stored_in_password_manager}` (1101 `{newcode}`, reply 1, then one verify). While `camera_no_pin` is set no verify is sent. Live 06/12: read "set" with FEATURE 1; removal "ok"; read "no PIN"; the robot pushed 10001.1103 = 2 after the removal and 1 after three Dock taps with the reset armed; first set answered 1 and the verify 2; real-time video gave no picture until the add-on restarted (the robot's video SDK had not reconnected). The app's forgot-PIN flow is not built.
- Route: `POST /api/setup/camera/pin` `{"new_pin", "new_pin_again", "stored_in_password_manager": true}` (4 digits, typed twice, not the current PIN), ingress only. Store the new PIN in your password manager before the call.
- Refused with 403 while the option `camera_pin_change` is off (the default), and with 409 when the add-on option `camera_pin` is set (an option wins over `setup.json` at the next start, so the old PIN would be tried again) or `setup.json` does not hold the PIN the camera runs with.
- Also refused with 409 while clips or a viewer run, within 10 minutes of the last attempt, with an unsettled pending change, or while the PIN latch is set.
- Order: verify the old PIN (piid 1102) and require code 2; write `camera_pin_pending` to `setup.json`; a guard ticket of kind `pin` over the exact params; 1101 `{oldcode, newcode, session}`; then verify the new PIN once and, if it fails, the old PIN once. "changed" stores the new PIN in `setup.json`; "unchanged" keeps the old one; if neither answers code 2 the latch is set and video stops. At most 2 failed tries of the robot's 5.
- Code 3 (locked), or a wrong answer with fail count 4 or more, stops at once and sets a hard latch that only `POST /api/setup/camera/pin_latch/clear` ends.
- After a restart with a pending change, it is settled at the first PIN verify.
- No PIN or PIN hash appears in logs, errors or answers. `GET /api/setup/status` carries `camera: {wired, pin_state, pin_pending, pin_change, pin_change_blocked}`.

### 6.8 Talk and listen in live video (`POST /api/talk`, `POST /api/listen`)
For the dashboard's Drive tab: hear the robot and speak through it while its live video is open. Built from the vendor app's code and run against a fake robot and hub, then run on the robot on 08/12 (0.3.11, [TESTED.md](TESTED.md)); details not marked otherwise are [inferred].

What the vendor app does (movahome-plugin r2582a, `analysis/mods/`):
- It has no separate "listen" switch. Its one audio button (`src_page_video_BaseMainPage.js:1157-1209`, `operateAudio`) starts the phone's talk channel and then calls `Monitor.startVoice` with `{"need_record_sound": <capability RECORD_SOUND>}` (`:1264-1348`), inside the monitor session the live video already holds. Switching it off calls `Monitor.stopVoice` (`:1169`). So one intercom per session carries both directions.
- `startVoice` and `stopVoice` are action 10001 aiid 2 piid 2 (`main_models_Monitor.js:217-241`). This add-on sends intercom as aiid 1 piid 1 (§6.3), which is the form that works on the test robot (say, live 04/12); it is kept.
- The app refuses audio during dust collection and mop washing, and pauses a running clean first (`BaseMainPage.js:1183-1204`). Not mirrored here: say and the assistant do not do it either.
- Its photo button during live video saves a frame from the player on the phone (`BaseMainPage.js:2745-2783`, `snapShot`); `Monitor.takePhoto` has no caller. The dashboard does the same: it saves a frame from its own video element. Home Assistant's `camera.snapshot` is no use here: it opened a second pull of the stream, and that timed out after 10 s (live 08/12). The hub now shares one pull; not tried again since.

Rules for both endpoints:
- Gate and errors as §2.1 and §3.1. 404 when real-time video is not configured.
- They work only inside a monitor session that a real-time viewer already holds, and never start one: without a viewer, or while say or the assistant holds the camera, the answer is 409 and no robot call is sent. The check runs under the camera's viewer lock (`open_viewer(join=True)`).
- While its intercom is on, each holds one viewer count of its own, so monitor end cannot overtake intercom end when the video closes first.
- One talk or listen change at a time; a second request waits.

`POST /api/listen` `{"on": bool}`:
- `on: true`: intercom start with `need_record_sound: true` in the open session. The intercom stays on. A refused or unanswered start sends intercom end and releases the count; 502 or the robot-error answer.
- `on: false`: intercom end, then the count is released. Off while already off is 200.
- Listening ends by itself when only its own viewer count has been left for 10 s (checked every 2 s; Home Assistant's stream may drop and pull again, and the session survives that) and after 600 s, so a closed browser tab leaves neither the microphone on nor the camera running. Shutdown ends it before the camera stops.
- Response: `{"ok": true, "listening": bool}`.

`POST /api/talk` `{"audio": "<base64>", "mime": "audio/mp4" | "audio/webm" | "audio/ogg"}`:
- `audio`: 1 to 1,000,000 base64 characters, strictly decoded, else 400. `mime`: parameters after `;` are ignored; it only selects one of three fixed ffmpeg input formats, else 400.
- ffmpeg reads stdin with that format forced and `-protocol_whitelist pipe`, at most 15 s, and writes the FLV of §6.4 step 3. A body that is not such a recording (a playlist, for example) fails there → 400; it opens no file and no URL (tested with the real ffmpeg). Under 1000 bytes of FLV counts as no sound → 400. MP4 must be fragmented, as a browser's MediaRecorder writes it: ffmpeg cannot seek on stdin, and a 15 s MP4 with its index at the end gave an empty FLV (measured with the local ffmpeg).
- While listening is on: `POST <HUB>/talk` only, inside the open intercom, as the vendor app. Otherwise: intercom start with `need_record_sound: false`, `POST <HUB>/talk`, intercom end (the order of §6.4 steps 4 to 6, minus the viewer).
- Total 50 s, then intercom end and 504. The consumer's `rest_command` timeout is 60 s. Home Assistant renders a `rest_command` payload of at most 256 KiB [inferred, not measured], so the dashboard records at 32 kb/s and sends at most 180 kB.
- Response: `{"ok": <hub 200>, "status", "hub", "listening": bool}`; a hub status other than 200 → 502.
- Logs carry byte counts, the format and timings, never the audio. Audio stays in memory.

Home Assistant side: the package [ha/mova_drive_audio.yaml](ha/mova_drive_audio.yaml) (`rest_command.mova_listen`, `rest_command.mova_talk`).

Live results, 08/12 (0.3.10): listen works (microphone sound in the playing video when on, silence when off, video undisturbed by intercom start and end). Talk failed with and without listening: hub 502, `sent=0 fails=0` after 10 s, which fits the talk client's own connection getting no answer to its voice request (10 s is its wait for the status). Every second pull of the stream stalled as well. So the robot seems to answer one xp2p connection at a time [inferred].

Since 0.3.11 the hub sends talk on the video's connection while `/live.flv` streams (VIDEO §5.6, `xnet live`): `POST <HUB>/talk` is unchanged for the caller, and its result line becomes `sent=N fails=M status=C`. With no video running the hub opens a connection as before, so say and the assistant work as they did.

Live checks, 08/12 with 0.3.11: (a) talk with listen off: `hub 200`, `sent` above 0, `status=200`, and the robot was heard; (b) talk with listen on: also `hub 200` and `status=200`, so `_live_talk` keeps the listening intercom open; (c) the video kept playing through both.

## 7. Robot Wi-Fi
Not ported (§10). The add-on never sends `wifi.info` with `get_ap`, so it never asks the robot for its saved networks and their passwords. The guard keeps allowing `wifi.info` with empty params only. No payload scrubber is built; §2.5 (never log payload values) still applies [inferred].

## 8. Config and packaging changes
- `addon/config.yaml` (keep the file flat for `tests/test_addon_packaging.py`):
  - `share:ro` in `map`, with slice 3 (§5.1);
  - `homeassistant_api: true`, with slice 4 (§2.6).
- No new options are needed [inferred]:
  - the voice folder is fixed (`/share/mova-voices`);
  - the HA base URL is fixed (`http://supervisor/core`);
  - the hub comes from `rt_url`;
  - the schedule write form (§3.5) is a code constant.
- PLAN §9 proposed Assist-pipeline options (`assistant_pipeline`, a direct LLM mode, a wake word). This spec implements the request-driven design the consumer uses instead. Those options stay future work.
- Standard library only. Any stdlib HTTP client works, but it must handle Content-Length, chunked and close-delimited bodies, because HA responses through the Supervisor can be chunked [inferred].

## 9. Consumer edits on the HA side
1. In every `rest_command` URL of the HA extras, say and assistant packages, replace the old add-on host with `<ADDON_HOST>:8099`. Paths and bodies stay the same [observed]. The Supervisor shows the hostname on the add-on's info page; it depends on the repository slug.
2. HA notification package: replace `sensor.<P>_entkalker` with the entity id the mova-local antiscalant entity already has (§4.7).
3. Set `device_name: "MOVA V50"` if the entity ids in the dashboard panel must stay unchanged (§4.1).
4. Remove the reference add-on's entities before the first start (§4.1).

## 10. Not ported
| Reference feature | Why |
|---|---|
| Pair base station (writes 99.28) | R12 |
| "Water system self-check" and "base station self-check" buttons (write 99.8 `bittest`) | R12. This is the item that put the robot into factory mode (RULES R12) |
| Upload robot logs (action 99/2) | R12 denies every siid 99 action; no consumer |
| Read robot Wi-Fi (button and sensor), the `wifi.info` `get_ap` guard change, the payload scrubber | no consumer; it would make the add-on request the robot's saved Wi-Fi passwords |
| Cruise schedule (8.5) decoding | no consumer |
| I-frame capture from any upload or 6.1 push | only the 6/1 reply of a mop-again press is used (§4.3) |
| Speaker-label stripping of STT text | origin unknown; text used as returned |
| German-named duplicate sensors | duplicates of integration entities (§4.7) |
| Talk web page, its WebSocket and the hub's live talk endpoint | no consumer (the panel and packages do not use them) |
| Album web page | no consumer: the HA album package uses an HA camera entity and HA's media folder |
| Last recording kept on disk | privacy (§6.5) |
| Writing CleanGenius or quick schedules | no consumer; decode only |

## 11. Open questions
1. Resolved: 7.4 value shape and catalogue format are in §5.2.
2. Resolved [observed 05/12, fw 4.3.9]: outcome A. Writing one entry to 8.2 merges by id; a second create kept the first entry, and enable and delete kept the others. `WRITE_FORM` stays `single`.
3. What `dos` in the I-frame tail means (used as the `MopAgain` value, default 1). Unit of `multime`.
4. How the hub's `POST /talk` sends audio to the robot (the xp2p library's talk path). The in-repo hub and wrapper do not do it.
5. Resolved: two FLV pulls cannot run at once, so the hub shares one between all viewers (VIDEO §5.6). Say and assistant still refuse while a viewer is open, until item 6 is settled. Live 08/12: a second pull stalled, and a talk client next to a pull sent nothing [so, inferred: one connection at a time]; §6.8 and VIDEO §5.6 (`xnet live`) keep everything on one connection.
6. Does intercom end disturb a live viewer that shares the session? Same rule until tested. §6.8 shares the session as the vendor app does; its live checks on 08/12 showed the video going on through listen on, talk and listen off.
7. Is 27.8 pushed when mop again starts, or must it be polled? The dashboard's 25 s check depends on it.
8. What 7.3 values mean during a voice-pack install.

## 12. Build order
Each slice is built and tested offline with the existing harness (`tests/conftest.py`: `running` broker, `Client`, `http_request`; the fake-robot pattern of `test_robot.py`). Every test must be able to fail: write it red first. Fixtures are synthetic: generated packs and catalogue, placeholder ids, no captured robot data.

Live tests run after each slice, short, with the robot docked unless noted. Every watch loop has a hard time cap. On any robot state outside the expected set, stop and send nothing more.

| # | Slice | Offline acceptance tests | Live test |
|---|---|---|---|
| 1 | Peer and JSON gate (§2.1), extras endpoints (§3), schedule codec | The three entry vectors and the room-code vector encode and decode exactly; a zones entry with negative coordinates decodes; decoded entries carry exactly the keys of §3.4. Every validation rule of §3 gets a 400 case, booleans as integers included. A non-object JSON body → 400; an oversize body → 413. A peer outside the four addresses gets 403 and the fake robot receives nothing; `/api/command` still refuses `172.30.32.1`. Wrong content type → 415. `add_zone` while docked → 409, nothing published. Schedule create: one 8.2 read, the backup file holds the read string, one 8.2 write with the exact string, one read-back, `ids` in the response. Read-back missing another id → 502 with `lost` and `before`. Replace of an id whose entry is not whole-house → 409, nothing written. 11th schedule → 409. Two concurrent schedule requests run one after the other. Robot code -1 → 502 with `result`. Delete sends 8/1 piid 3 `"<id>"`. The `list` write form sends the fresh entries with the target replaced. No 8.2 string in the log capture. | Obstacle ignore on, then off. Schedules: save 8.2; create two disabled one-shot whole-house entries; toggle one; delete both; confirm 8.2 is byte-identical to the start. The result decides A or B (§3.5). `add_zone` waits for the slice 2 room clean. |
| 2 | Buttons, select, sensors (§4) | Retained configs carry `default_entity_id` with the ids of §4.2/§4.5. Each button press publishes the exact robot command; a retained press publishes nothing. Mop again: not docked → nothing; a usable fresh tail sends the exact 4/1 payload; empty `CleanArea` → nothing after the 6/1; an object-name reply waits for exactly that upload; the same `multime` twice → second press sends nothing. Sensor states follow §4.5 for each 27.x value, unknown included. 8.2/27.x/7.2/7.3 are read at connect and absent from `/api/state`. | Test sound. Sensors show values. Mop again with no dirty area sends nothing. Then one short single-room clean covering `add_zone` (one small rectangle), skip current area and cancel mop again. Find pet: one press, then stop and dock. |
| 3 | Voice packs (§5) | Route: a non-device peer or an empty `device_ip` → 403; `..`, `%2f`, a symlink out of the folder and a non-`.pack` name are refused; the device peer gets the bytes with Content-Length; a GET under `/voice/` is never answered `200 "ok"`. Select: options list only valid catalogue keys with a file; not docked → nothing written; a size or MD5 mismatch → nothing written. With a synthetic pack `TEST1.pack` holding the 20 bytes `synthetic voice pack`, a catalogue entry with that MD5 and size, and `advertise_host` `ha.example.test`, the 7.4 value is exactly `{"id":"TEST1","url":"http://ha.example.test:19980/voice/TEST1.pack","md5":"b224245b1c6f21346bb1b08fd64b9a0f","size":20}`. 7.2 = `TEST1` within 2 min → success. | Install one pack, press test sound. A GET from another LAN host gets 403. |
| 4 | `/api/say` (§6.4) | Fake Supervisor server and fake hub: the request carries the bearer token, and the token appears in no log or response. Exact robot order: viewer open (unlock, monitor start), intercom start `need_record_sound:false`, hub `/talk` with `video/x-flv`, intercom end, monitor end. Hub 500 → HTTP 502, intercom end still sent. Intercom start timeout → intercom end still sent. Request cancelled mid-talk → intercom end and monitor end still sent. Live viewer open → 409; clips running → 409; a second say while one runs → 409. A TTS `path` outside the pattern is not fetched. ffmpeg tests skip if ffmpeg is missing; the others stub it. | Against the user's external hub only: one short sentence; `/api/live/status` and the robot show no session left. |
| 5 | `/api/assistant` (§6.5) | One monitor start and one monitor end for the whole request; intercom start `need_record_sound:true`, end, then start `false`, end. The FLV read stops at `seconds`. STT gets the exact `X-Speech-Content` header. A `conversation_id` is reused within 300 s and not after. Empty STT text → no conversation call. `seconds` `"abc"`, NaN or `true` → 400. A bad entity id (`stt.x/../y`) → 400 with no HA call. Total timeout → 504, intercom end and monitor end sent. No file written under the data folder or `/tmp`. | Against the user's external hub only: one 3 s push-to-talk; no new file under `/data` or `/tmp`. |
