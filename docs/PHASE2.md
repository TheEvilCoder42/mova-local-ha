# mova-local phase 2: all app features, built-in hub, guided setup (spec)

Status: design only. Base: main f16526e (add-on 0.1.9 + own xnet client merged). Already done at that base: the `rt_pull`/`xp2p_lib` paths are removed (C5 last row) and the home-capture replay fixture never entered main (H2 is done; its replay test was dropped).

## 0. How to read this

Conventions and placeholders: `PROTOCOL.md` §0, `EXTRAS.md`, `ENTITIES.md` (`<DID>`, `<P>`, `<base>`, `<HA_IP>`, `<PK>`, `<DN>`, `<SECRET>`).

Evidence tags:
- `[T file:line]`: Tasshack dreame-vacuum v2.0.3 (MIT), path under `custom_components/dreame_vacuum/`. Line numbers come from `grep -n` on that tag. Ids (`siid.piid`, `siid/aiid`) are those of `mova_local/tables.py`, which was extracted from `dreame/types.py:1596-2021`.
- `[dump]`: the entity existed for this robot (fw 4.3.9) under Tasshack. `[dump!]`: existed but was unavailable when the dump was taken (CleanGenius was on; that is not "unsupported"). `[absent]`: Tasshack created no entity for this robot.
- `[observed]`: in this repo's code, tests or live notes. `[inferred]`: reasoning of this spec. `[unpinned]`: I could not pin the call or payload from the sources I had; do not build it before the named check.

Safety classes:
- **H** harmless: a setting; undo = write the old value.
- **M** moves the robot or starts a station cycle; stop and dock still work.
- **R** reversible map or schedule change (undo = the inverse edit).
- **X** irreversible or map-destroying.
- **N** never exposed.

Decisions in one place:
1. One add-on. The hub moves into `mova_local` and the add-on runs on the host network (§C).
2. Every new entity comes from a table-driven provider; the shared files get one seam each, in a serial first slice (§E S0).
3. Class X never becomes an HA entity, an MQTT command or a `rest_command` target. It exists only in the add-on's ingress page, behind a typed confirmation and a one-shot guard ticket (§B).
4. The "Tencent licence" is not something a user obtains. Its three values are free strings that only have to match our own hub, so setup generates them (§D4).
5. The TLS chain for the robot broker stays the one thing a user must bring. Nothing in the repo ships, fetches, extracts or names one (§D2).

---

## A. Feature inventory

Already local (not repeated below): the 49 entities of ENTITIES §5, the extras of EXTRAS §4 (antiscalant, mop again, skip area, find pet, test sound, schedules for whole-house cleans, extra zone, obstacle ignore, voice packs), say, push-to-talk assistant, near-live clips, real-time video.

Existence rule for every row [inferred]: an entity is published only when the robot answered the property read with a value (this robot answers `code -1` for services it lacks [observed]); a 4.50 key only when it is in the 4.50 list; 4.22 bits only when 4.22 reads as an int. This replaces Tasshack's capability tables and lets other models work without a model list.

### A1. Settings: switches

Write shapes:
- plain: `set_properties siid.piid = 0|1` (bool for 5.1) [T dreame/device.py:3000].
- 4.50 key: `set_properties 4.50 = {"k":"<key>","v":<int>}` (string) [T dreame/device.py:6112-6132]; read from the 4.50 list (`entities.auto_switch`).
- 4.22 bit: read 4.22 (int), set or clear the bit, write the int back [T dreame/device.py:6074-6092, 6042-6071]. If 4.22 reads as a JSON string on another firmware, write `{"<name>":bool}` as a string instead [T same]; a dict value is refused by the guard and must stay refused.

All class H, all possible without the cloud. Entity: MQTT `switch`, id `switch.<P>_<suffix>`.

| Group | Suffix (id) [T switch.py:line] |
|---|---|
| Cleaning | `resume_cleaning` (4.11) :41, `carpet_boost` (4.12) :47, `obstacle_avoidance` (4.21) :52, `customized_cleaning` (4.26) :57 [dump!], `self_clean` (4.34) :122, `intelligent_recognition` (4.49) :145 [dump!], `clean_carpets_first` (28.2) :464, `dynamic_obstacle_cleaning` (28.18) :529, `obstacle_crossing` (28.38) :516 (phase 3: retired, now the select `obstacle_crossing_mode`, ENTITIES §5.8), `side_brush_carpet_rotate` (28.29) :487, `hair_compression` (28.28) :481, `mopping_with_detergent` (28.52) :189, `smart_mop_washing` (28.22) :470, `silent_drying` (28.27) :476 |
| Device | `child_lock` (4.27) :61, `ring_light_always_on` (28.61) :511, `lds_state` (28.4) :541, `multi_floor_map` (6.7) :100 (see §B: with it off, deleting any map deletes all [T dreame/device.py:6915-6916]; phase 3: no switch, 6.7 is written only by the ingress route `x/multi_floor`, A5), `voice_assistant` (7.5) :219, `off_peak_charging` (3.3, JSON, A3) :400 |
| Do not disturb | `dnd` :73 (A3), `dnd_disable_resume_cleaning` (28.14) :79, `dnd_disable_auto_empty` (28.15) :86, `dnd_reduce_volume` (28.16) :93 |
| 4.50 keys | `auto_drying` AutoDry :152, `fill_light` FillinLight :326, `collision_avoidance` LessColl :333, `stain_avoidance` StainIdentify :338, `floor_direction_cleaning` MaterialDirectionClean :346, `intensive_carpet_cleaning` CarpetFineClean :358, `side_reach` SbrushExtrSwitch :364, `mop_extend` MopExtrSwitch :370, `gap_cleaning_extension` LacuneMopScalable :388, `mopping_under_furnitures` MopScalable2 :394, `human_follow` MonitorHumanFollow :413, `max_suction_power` SuctionMax :421 [dump!], `uv_sterilization` UVLight :443, `streaming_voice_prompt` MonitorPromptLevel :457 (phase 3: retired, now the select `video_prompt_level`, levels 0/1/2, ENTITIES §5.8) |
| 4.22 bits | `ai_furniture_detection` 1 :283, `ai_obstacle_detection` 2 :258, `ai_obstacle_picture` 4 :268, `ai_fluid_detection` 8 :288, `ai_pet_detection` 16 :273, `ai_obstacle_image_upload` 32 :263, `fuzzy_obstacle_detection` 256 :295, `pet_picture` 512 :307, `pet_focused_detection` 1024 :312, `large_particles_boost` 2048 :319 |
| Derived | `mop_washing_with_detergent` :180 [unpinned: which property it writes on this model; 4.37 was absent]; `camera_light_brightness_auto` :549 [dump!] [unpinned, see A2] |

`[absent]` on this robot, built only through the existence rule and never live-tested here: `tight_mopping` 4.29, `auto_dust_collecting` 15.1 as a switch, `carpet_recognition` 4.33, `water_electrolysis` 4.32, `auto_water_refilling` 4.51, `auto_add_detergent` 4.37, `map_saving` 13.1, `auto_change_mop` 28.62, `dust_bag_drying` 28.48, `lift_chassis_on_carpet` 28.60, `close_roller_cover_on_carpet` 28.69, `active_suspension_crossing` 28.84, `pressurized_cleaning` 28.53, and the 4.50 keys PetPartClean, MeticulousTwist, SmartCharge, SmartDrying, HotWash, SuperWash.

Availability: only the rules ENTITIES §5.4 already uses (`genius`, `custom`, `task_open`, mode). Tasshack's full table [T dreame/types.py:2022-2307] is not ported; a write the robot refuses shows as an unchanged state after the re-read.

### A2. Settings: selects and numbers (class H)

| Suffix | Id and write | Source | Note |
|---|---|---|---|
| `volume` (number 0..100) | 7.1 | [T number.py:59, dreame/device.py:4066] | live-checked through the relay. No test sound after a write (Tasshack plays 7/2) |
| `drying_time` (select, hours) | 4.40 | [T select.py:251] | live-checked through the relay |
| `carpet_cleaning` | 4.36 | [T select.py:231, dreame/device.py:6273] | Tasshack also flips carpet switches around it [unpinned which on this model] |
| `cleangenius_mode` | 28.5 | [T select.py:425] | |
| `water_temperature` | 28.8 | [T select.py:432] | |
| `auto_lds_coverage` | 28.3 | [T select.py:439] | |
| `low_lying_area_frequency` | 28.51 | [T select.py:294] | |
| `battery_charge_level` | 28.47 | [T select.py:410] | |
| `mop_extend_frequency` | 4.50 `ExtrFreq` | [T select.py:361] | |
| `self_clean_frequency` | 4.50 `BackWashType`, then a self-clean value write | [T select.py:369, dreame/device.py:6213-6245] | [dump!]. The follow-up value depends on the mode; port the three branches |
| `self_clean_area`, `self_clean_time` (numbers) | byte 1 of 4.23 | [T number.py:86,116, dreame/device.py:4137-4161, 2183-2210] | [dump!]. Same 4.23 read-modify-write as the cleaning-mode select |
| `wetness_level` (number 1..32) | 28.1 | [T dreame/device.py:4195-4225] | [dump!]. Above 26 Tasshack first lowers the self-clean value to 20 |
| `auto_empty_mode` | 15.1 as an int | [T select.py:446, dreame/device.py:6247] | option values [unpinned: `tables.AutoEmptyMode` vs `AutoEmptyModeV2`; read 15.1 first] |
| `washing_mode` | 4.46, or 4.50 `SuperWash`; clears 28.22 | [T select.py:469, dreame/device.py:4360-4378] | multi-write; port as written |
| `voice_assistant_language` | 7.10 | [T select.py:274, dreame/device.py:4345] | [dump!]. Useless offline unless A9 voice wake works locally |
| `map_rotation` | map edit `smra` (A5) | [T select.py:478, dreame/device.py:6569-6587] | R |
| `selected_map` | map edit `sm` (A5) | [T select.py:491, dreame/device.py:6886-6894] | [dump!] R |
| `camera_light_brightness` (number) | 10001.9 with an object value | [T number.py:142, dreame/device.py:6171-6181] | [dump!]. Phase 3: built as number `video_fill_light` (40..100) and switch `video_fill_light_auto` ("101"): action 10001/3 piid 9, value JSON `{"session","value":"40".."101"}` with the open viewer's session (guard R20), so only while a real-time viewer is open (`camera.FillLight`) |

`[absent]`: `water_volume` 4.5, `carpet_sensitivity` 4.28, `auto_empty_frequency` 15.2, `mop_wash_level` 4.46 as its own select, `mop_pressure` 28.86, `scraper_frequency` 28.54, `mopping_type`, `custom_mopping_route`, `wider_corner_coverage`, `mop_pad_swing`, `auto_recleaning`, `auto_rewashing`, `mop_clean_frequency`, `mop_cleaning_remainder` 4.16, `auto_empty_area` 28.95 (phase 3: built as a number with the existence rule).

Phase 3 changes to the rows above (`auto_empty_mode`, `drying_time`, `carpet_cleaning`, `voice_assistant_language`, new detergent and obstacle selects): ENTITIES §5.8.

### A3. Do not disturb, off-peak charging (class H)

- DND simple form: 5.1 (bool), 5.2 and 5.3 (`"HH:MM"`) [T dreame/device.py:4273-4293].
- DND task form: 5.4 = JSON list of `{"id","en","st","et","wk","ss"}`; delete = action 5/1 with piid 4 = id [T dreame/device.py:4227-4271, 4433-4469].
- Which form this firmware uses is [unpinned]: read 5.1 to 5.4 once (read-only, Q9) and build only that form.
- Phase 3: the task form is read live; extra periods are added, edited and deleted through `GET`/`POST /api/settings/dnd` (ENTITIES §5.8). The first period stays the `dnd` switch.
- Off-peak charging: 3.3 = JSON string `{"enable":bool,"startTime":"HH:MM","endTime":"HH:MM"}` [T dreame/device.py:4295-4343].
- Entities: the two switches of A1, and `text.<P>_dnd_start`, `_dnd_end`, `_off_peak_charging_start`, `_off_peak_charging_end` with pattern `HH:MM`. HA's MQTT discovery has no `time` platform [inferred], so these four ids change domain from `time.` to `text.`.

### A4. Tasks (class M)

All are action 4/1 with piid 1 = status and piid 10 = a compact JSON string [T dreame/device.py:4596-4619]. Exposed as `vacuum.send_command` commands in the closed table of ENTITIES §2.3, same validation style and rate class as `clean_segment`.

| Command | Robot call | Source | Note |
|---|---|---|---|
| `clean_zone` `{zones:[[x0,y0,x1,y1],...], repeats}` | status 19, `{"areas":[[x0,y0,x1,y1,repeats,suction,water],...]}` | [T dreame/device.py:4763-4884] | Tasshack first turns CleanGenius off (4.50 `SmartHost` 0) and restores it later (:4853-4858). Whether this robot needs that: Q10 |
| `clean_spot` `{points:[[x,y],...], repeats}` | status 20, `{"points":[[x,y,repeats,suction,water],...]}` | [T dreame/device.py:4988-5095] | point must be inside the map |
| `goto` `{x,y}` | status 23, `{"tpoint":[[x,y,0,0]]}` | [T dreame/device.py:5097-5197] | camera patrol to a point. Without "cruising" Tasshack fakes it with a tiny zone clean (:5136-5196); not ported |
| `follow_path` | status 22, `{"tpoint":[...up to 20]}` | [T dreame/device.py:5199-5271] | built only if `goto` works |
| `start_shortcut` `{id}` | status 25, piid 10 = `"<id>"`, id 25..128 | [T dreame/device.py:5273-5330] | list from 4.48 (base64 names) [T :5674-5700] |
| shortcut create, edit, rename, pin, delete | action 4/8, piid 10 = `{"cmd":"EDIT_COMMAND","params":{"id":n,"type":1..4,...}}`; tasks read with `GET_COMMAND_BY_ID` | [T dreame/device.py:3785-3801, 6317-6400] | Phase 3: built in `shortcuts.py`, routes `/api/shortcuts/*` (EXTRAS §3.9). R for create, edit, rename and pin; X for delete (ingress only, typed name, tasks journaled first, guard ticket `shortcut`). Pin form [unpinned] |
| `start_fast_mapping` | status 21, no piid 10 | [T dreame/device.py:5332-5366] | **X** [inferred]: with multi-floor off a new map replaces the saved one. Ingress only (§B). Phase 3: `x/mapping` answers 409 unless 6.7 reads 1 whenever a saved map exists (or no /9 is known yet) |
| `start_mapping` (clean while mapping) | status 2, piid 10 = `"3"` | [T dreame/device.py:5368-5390] | [absent] as an entity. Same class as fast mapping |
| mop again | exists (EXTRAS §4.3) | [T dreame/device.py:5630-5672] | still waits for a live proof |

Station cycles, action 4/4 with piid 10 [T dreame/device.py:5392-5405]:

| Button | Value | Source | Class |
|---|---|---|---|
| `manual_dust_bag_drying` | `"14,1"` start, `"14,0"` stop | [T button.py:249, dreame/device.py:5537-5565] | M |
| `water_tank_draining` | `"7,1"` | [T button.py:260, dreame/device.py:5567-5579] | M [dump!]; drains water, needs a drain |
| `empty_water_tank` | `"9,1"` | [T dreame/device.py:5569-5573] | [absent] |
| `base_station_cleaning` | `"5,1"` | [T button.py:281, dreame/device.py:5597-5628] | M |
| `clear_warning` | action 4/3, piid 10 = `"[<error code>]"`; drainage warning: 4.60 = 0; low water: 4.41 = 1 | [T button.py:205, dreame/device.py:5866-5940] | H |
| `base_station_self_repair` | writes siid 99 (`bittest`) | [T dreame/device.py:5581-5595] | **N** (R12: on this firmware that item is also a factory test) |

### A5. Map edits

One call: action 6/2 with piid 4 = a compact JSON string [T dreame/device.py:6480-6552]. After an edit the robot uploads the saved map again [observed for rename]. Coordinates are robot millimetres.

| Feature | Payload | Source | Class |
|---|---|---|---|
| Rename room, set room type | `{"nsr":{...}}` (+ `"mapid"`) | [T dreame/device.py:7687-7739] | R. Rename is live-proven through the relay. Phase 3: a type change sends every typed or named room as read plus the changed one; the changed room's index is the next free one for its type [inferred] |
| Cleaning sequence, room order | `{"cleanOrder":[ids]}` or `{"cleanareaorder":[{"<id>":n},...]}` | [T dreame/device.py:7147-7198, 7741-7749] | R. Which form: by a capability flag [unpinned: look for the key in the saved map tail] |
| Per-room settings (suction, humidity, times, mode, route) | `{"customeClean":[[id,suction,water,times,mode?,...],...]}`; water 5/16/27 on this kind of robot | [T dreame/device.py:7200-7427] | R. Needs `customized_cleaning` on. The list must carry every room. Phase 3: `POST /api/rooms/settings` writes fields 4-6 too (mode, route with mop water and mop effect packed, mop temperature); names of the packed parts [inferred] |
| Room floor material and direction | `{"nsm":{...},"mapid":id}` | [T dreame/device.py:7551-7621, 7845-7905] | R. Phase 3: `POST /api/rooms/floor` takes one room or a `rooms` list and sends the selected map's id (left out while no selected map is known) |
| Hide or show a room | `{"delsr":[...]}` | [T dreame/device.py:7623-7653, 7907-7912] | R |
| No-go zones, no-mop zones, virtual walls | `{"vw":{"line":[...],"rect":[...],"mop":[...]}}` (+ `"temp":{}` when the map is not saved) | [T dreame/device.py:6589-6606] | R. Always sends the full set: read the current `vw` from the tail first (`dreame/map.py:5325`). Phase 3: `POST /api/mapedit/zones` echoes every saved `vw` key (`addcpt`, `nocpt`, `cliff` included); a new rect or mop item gets a 5th value 0 (the angle) |
| Carpets (add, delete, type) | `{"cpt":{"addcpt":[...],"nocpt":[...]}}`, `carpetcleanset` | [T dreame/device.py:6608-6730, 7429-7549] | R. Phase 3: `POST /api/mapedit/carpets` (add own carpets, id -1; remove = send `addcpt` without the item [inferred]), `carpets/masks` (`nocpt`, not live-tested) and `carpets/cleanset`. `carpetmaterial` and `carpettassel` are not used by the app and are no longer allowed (guard R13) |
| Thresholds, ramps | `{"vws":{"vwsl":[...],"npthrsd":[...],"ramp":[...]}}` | [T dreame/device.py:6732-6778] | R. Phase 3: `POST /api/mapedit/thresholds`, at most 20 per list, other `vws` keys echoed. Whether the 5th value of a saved `vwsl` item is a marker [unpinned] |
| Curtains, low-lying areas, furniture, predefined points | `curtain.line`; `spoint`/`tpoint`; furniture and low-lying built by the editor | [T dreame/device.py:6780-6847] | R. Phase 3: `POST /api/mapedit/curtains` (at most 10) and `POST /api/mapedit/low_lying` (`asa`, with `hide_sneak` sent as read). Furniture: `POST /api/mapedit/furniture` `{map_id, add?, move?, remove?}` sends the full `{"mapfurniture_v2":[...]}` list (slice F, catalogue types 1-25, at most 30 rows); the robot keeping our fid [inferred]. The v1 `mapfurniture`/`mfet` form stays denied |
| Obstacle ignore | exists | | R |
| Router position (Wi-Fi map) | `{"wrp":[x,y]}` | [T dreame/device.py:6451-6460] | R |
| Rename map, rotate map | `{"nrism":{id:{"name":s}}}`, `{"smra":{id:{"ra":deg}}}` | [T dreame/device.py:6554-6587] | R |
| Select map (multi-floor) | `{"sm":{},"mapid":id}` | [T dreame/device.py:6886-6894] | R (already sent by `commands.py`) |
| Multi-floor maps on or off | `set_properties 6.7 = 0\|1`, alone | PLAN3 §2 | Phase 3: only through the ingress route `POST /api/mapedit/x/multi_floor` with guard ticket `multi_floor` (R18); "off" answers 409 unless /9 lists exactly one map. `GET /api/mapedit/multi_floor` reads it |
| Merge rooms | `{"msr":[a,b,...],"mapid":id}` | [T dreame/device.py:7093-7116] | **X** (per-room settings are lost; undo is a split that will not give the old border). Phase 3: 2 to 20 rooms |
| Split a room | `{"dsrid":[x0,y0,x1,y1,room],"mapid":id}` | [T dreame/device.py:7118-7145] | **X** |
| Edit walls and doors | editor-built `walls_info` | [T dreame/device.py:6849-6884] | R. Built in 0.3.2: `POST /api/mapedit/floor_plan/wall` (6/2 `wallInfoV3` + `doorInfoV3`, walls read from the saved map's `walls_info`). Live 06/12: a wall move was stored by the robot (new /9 within 2 s) and undone. The per-model config enables the wall editor; the earlier "hidden" reading came from the app's defaults |
| Temporary map: save, discard, replace | `{"cw":5}`, `{"cw":0}`, `{"cw":1}` (+ `mapid`) | [T dreame/device.py:6931-6953] | **X** (replace overwrites a saved map) |
| Delete map | `{"cm":{}}` (+ `"mapid"`) | [T dreame/device.py:6896-6929] | **X**. With multi-floor off it deletes every map (:6915-6916) |
| Back up map | action 6/3, piid 4 = `"<map id>"`; progress in 6.14 | [T dreame/device.py:7049-7091] | H [inferred]; whether it replaces an older robot backup: Q2 |
| Restore map | `set_properties 6.10 = {"map_id":id,"map_url":"<url>"}`; progress in 6.11 | [T dreame/device.py:6955-7047] | **X**, and the undo tool for everything above (§B3) |
| 6.16 `restore_map_from_data` | | `tables.py` only | **N** [unpinned] |

### A6. Maps to look at (no robot write except where noted)

| Feature | How | Source | Without the cloud |
|---|---|---|---|
| Saved maps (all floors) | entries of upload `/9` (`mapstr[]`), rendered by `mapimg.py` | ENTITIES §6 | yes |
| Zones, walls, carpets, obstacles, path on the image | tail keys `vw`, `carpet_info`, `ai_obstacle`, `tr` | [T dreame/map.py:5325, 5423, 5148] | yes; drawn as an SVG overlay by the editor page, not into the PNG |
| Obstacle photos | list from `ai_obstacle` in the live tail (14 strings per entry [observed]); file by one 4/6 per photo through `photos.py` (ledger, R2, R3); the upload is a plain JPEG | HA-INTEGRATION §7 | yes. Deletes the robot's copy, as today |
| Recovery maps (list, pictures) | list object named by 6.9; entries `time`, `thb`, `rismobj`, `objname`, `first` | [T dreame/device.py:974-991, dreame/map.py:1767-1800] | yes, from the upload store |
| History maps (one per clean) | file named by event 4.1 piid 9 | [T dreame/device.py:5995-6026, dreame/map.py:1303-1340, dreame/types.py:4505-4511] | only if the files are not encrypted. A `,<key>` suffix means AES with the vendor IV, which this repo must not contain (R6). [unpinned]: Q7 settles it offline |
| Wi-Fi map | action 6/4, then the robot uploads | [T dreame/map.py:443-449] | reported working through the relay; object and format [unpinned] |
| Cruise history | event store | [T dreame/device.py:9804] | [dump!] [unpinned] |

### A7. Consumables (class X: a reset cannot be undone)

Action `<siid>/1`, `in: []` [T button.py:38-186, dreame/types.py:1973-2021].
- On this robot [dump]: main brush 9/1, side brush 10/1, filter 11/1, sensors 16/1, wheel 30/1, antiscalant 31/1 (exists).
- `[absent]`: 17/1, 18/1, 19/1, 20/1, 24/1, 25/1, 26/1, 29/1, 32/1, 33/1, 35/1, 36/1, 37/1, 38/1 (existence rule on the matching `*_left` property).
- No reset has ever been live-tested (Q16).

### A8. Missing sensors (read-only)

`dust_bag_drying_status` 27.18, `dust_bag_drying_left` 27.17, `dust_collection` 15.3, `relocation_status` 4.20, `status` 4.1 (Tasshack id `status_2`), `task_type` 4.58, `stream_status` 10001.1, `firmware_version` (from `dev_start`), `mapping_time`, `cruising_history`; binary sensors `charging_state` (3.2), `lds_status` 27.6, `maintenance` (any consumable at 0) [T sensor.py, binary_sensor.py]. Name tables as ENTITIES E4. Issue #12 added percent (`%`) and hours (`h`, duration) sensors for every station part without one, named as its two properties (for example `fluffing_roller_dirty_left` 32.1, `fluffing_roller_dirty_time_left` 32.2), published once the part was counted above 0 (the `tracked_parts` rule of #3).

### A9. Schedules, voice, camera

| Feature | Call | Class | Without the cloud |
|---|---|---|---|
| Room and zone schedules (write) | 8.2, entry format of EXTRAS §3.4; phase 3 adds shortcut and CleanGenius entries and the selected map id (EXTRAS §3.6) | R | yes |
| Cruise and pet-cruise schedules | 8.5, 8.6; delete 8/2, 8/3 | R | Phase 3: cruise (8.5) built in `cruise.py` (EXTRAS §3.10). There is no 8.6 or 8/3: the robot answers a read of 8.6 with code -1 (06/12) and the app's pet monitoring page writes 8.5. Write padding [unpinned] |
| Live talk (hold to speak) | intercom start, then chunked FLV audio to the hub | H | yes, after §C (`/talk_live`) |
| Voice assistant wake word, custom wake word, "GPT" assistant | 7.5, 7.10, 7.14, 7.20-7.23 | H | settings can be written; the assistant itself is a cloud service, so **no** [inferred]. Our push-to-talk assistant is the local replacement |
| Human follow, video prompt level | 4.50 keys (A1); follow state 10001.110 | M | human follow: switch only, behaviour [unpinned]; the prompt is the select `video_prompt_level` (phase 3) |
| Camera photo (robot "take photo") | VIDEO §6 | | **no**: the file is encrypted with a vendor IV (R6). Use a frame of the real-time stream |
| Obstacle videos | 28.13, 10001.111, 10001.112 | | Not a feature on this firmware: 28.13 is a debug overlay (written by nobody, guard R16) and 10001.112 is absent (PLAN3) |
| Tease-pet sounds | action 7/2 piid 4 = 684..688; 4.22 bit 16 set first when off | H | Phase 3: five buttons (`teasepet.py`, EXTRAS §4.8), one sound per 5 s |
| Camera PIN change | 10001/4 piid 1102 (verify), 1101 (change) | X | Phase 3: built, setup page section 6, option `camera_pin_change` (default off), guard ticket `pin` (EXTRAS §6.7). PIN removal (1103) and forgot-PIN (1104) are denied from every origin |

### A10. Not possible locally, by design or by nature

- Firmware updates for robot and station (signed packages come from the vendor cloud). Path stays: DNS overrides off, power-cycle, update in the vendor app, overrides on.
- First pairing and Wi-Fi provisioning (vendor app, once).
- The voice-pack catalogue (the user supplies packs, EXTRAS §5), vendor push notifications (HA notifications instead), account and device sharing, remote access through the vendor (HA remote access instead), cloud AI assistant, weather or city features (7.7).
- App features I could not see in any source I had (no app source was in scope): pet-zone and furniture editing in 3D, detergent dosing levels, station water-hardness, custom wake word training. Listed so nobody assumes they were checked: all [unpinned].

---

## B. Safety design

### B1. What the guard allows today (read from `guard.py`)

Any `action` and any `set_properties` outside siid 99 and outside 4/6 passes, from all three origins. So map delete, merge, split, restore (6.10) and every consumable reset already pass today, from the debug endpoint and from the integration relay too. Phase 2 therefore mostly adds denials.

### B2. Guard changes (exact)

Stricter:

| Rule | Text |
|---|---|
| **R13 map edit allowlist** | For action 6/2: exactly one `in` item, piid 4, a string that parses as a JSON object with no duplicate keys (as 4/6 is parsed today). Every top-level key must be in a closed table. Free keys: `nsr`, `cleanOrder`, `cleanareaorder`, `customeClean`, `nsm`, `asa`, `hide_sneak`, `mapfurniture_v2`, `obstacleconfirm` (phase 3), `carpetcleanset`, `delsr`, `vw`, `vws`, `cpt`, `curtain`, `spoint`, `tpoint`, `obstacleignore`, `wrp`, `nrism`, `smra`, `sm`, `mapid`, `RoomMopType`, and the keys this repo already sends: `addclean`, `cr`, `skipclean`. Ticket keys: `msr`, `dsrid`, `cw`, `cm`. Any other key: denied. The guard republishes the canonical re-serialised JSON, never the caller's string |
| **R14 tickets** | A ticket key, `set_properties` 6.10, and action 4/1 with piid 1 = 21 or (piid 1 = 2 and piid 10 = `"3"`) need a ticket: `guard.issue_edit(kind, digest)` stores sha256 of the canonical params for 120 s; `check()` consumes it. Tickets are honoured from `INTERNAL` only. From `RELAY` and `DEBUG` these calls are denied. Same pattern as `issue()` for 4/6 |
| **R15 restore URL** | 6.10 passes only when its value is a JSON object with exactly `map_id` (int) and `map_url`, and `map_url` equals `http://<advertise_host>:<upload_http_port>/mapvault/<name>` for a name the vault issued in the same ticket. 6.16 is denied from every origin |
| **R16 engineering switches** | `set_properties` on these siid 28 piids is denied from every origin: 23, 26, 31, 33, 34, 41, 79, 85, 93, 94, 103, 108 (health-check and alarm blocking, sensor shielding, test, demo, store and memory-reset switches) [inferred from their names in `tables.py`; none has a consumer] |
| R12 | unchanged. It already blocks Tasshack's self-repair button (99.8) |

Narrow allows (the only widening):

| Rule | Text |
|---|---|
| **R4a setup licence** | `vendor_lic` is also accepted from `INTERNAL` when, and only when, the canonical params are byte-equal to (a) the generated `tx` licence stored by setup, or (b) the stored backup object of the robot's original licence, and a backup file exists (§D4). All R4 field checks still apply to (a). The debug-origin path stays as it is |

Not changed: consumable resets stay allowed by the guard (it has no way to tell a wanted reset from an unwanted one). Their protection is in B4.

Tests first, in `tests/test_guard.py`: each ticket key without a ticket, with an expired ticket, with a ticket for other params, from `RELAY` and `DEBUG` with a valid ticket (all denied); an unknown top-level key; duplicate keys; `mapid` alone; 6.10 with a foreign host, an HTTPS URL, a path outside `/mapvault/`; each R16 piid; R4a with one byte changed, and with no backup file. Positive controls: every payload the repo sends today (`sm`, `cr`, `skipclean`, `addclean`, `obstacleignore`, room clean, find pet) still passes.

### B3. Map vault: backup before, restore after

What Tasshack's restore does: it writes 6.10 with a download URL of a recovery archive that the robot itself uploaded earlier (`objname` in the recovery list) [T dreame/device.py:7005-7047, dreame/map.py:1391-1410]. The robot fetches that URL. So a local restore is possible in principle: we already receive those uploads, and we can hand the robot a URL on our own upload port. It has never been tried locally (Q1). The `/9` copies are the saved-map list we render from; they are not what the restore takes [inferred from the code path].

Design (`mapvault.py`):
1. Every upload of a recovery list or recovery archive is copied to `/data/mapvault/<map id>/<UTC>-<sha256[:8]>`, never overwritten. Keep the newest 20 per map, plus every copy made in step 2.
2. Before any class X map edit: send 6/3 for that map, wait for 6.14 to leave "running" with success and for a new archive to land (60 s). No new archive: the edit is refused. The user can override that for merge and split, never for delete, replace or restore.
3. A snapshot of `/9` is stored beside it, so the page can show what the map looked like.
4. Restore: the page lists vault entries (time, thumbnail when decodable). A restore takes a fresh backup first (step 2), then a ticketed 6.10 write whose URL is served by the upload server from the vault, to `device_ip` only, exact name only (same checks as the voice-pack route).
5. Preconditions for every class X edit: robot on the dock, no open task, no temporary map, 6.11 and 6.14 not "running" [T dreame/device.py:6955-6975]. Checked from a fresh read, not the cache.

Until Q1 passes, the page shows class X map edits as "not available: restore is unproven on this robot" and the tickets are never issued. Rename, order, zones and per-room settings do not wait for it.

### B4. Confirmations and where each class may be triggered

| Class | MQTT entity or `send_command` | `/api/*` from HA (`rest_command`) | Ingress page |
|---|---|---|---|
| H | yes | yes | yes |
| M | yes (rate limits of ENTITIES §7.6) | yes | yes |
| R | no entity; `send_command` only for `selected_map` and `map_rotation` | yes, each with an inverse recorded in `/data/map_edits.jsonl` (the payload sent and the tail values it replaced) | yes, with an undo list |
| X map | no | no (403 for every peer but the ingress proxy) | yes: the user types the map or room name, the server issues the ticket, one use |
| X reset | button, **disabled by default**, entity category `config`, one press per 60 s per button; the percentage and hours before the press go to the event log | no | yes, with a confirm dialog |
| N | no | no | no |

Why class X is kept off MQTT and off HA services: a retained or replayed message, an automation typo, or a voice assistant that picks the wrong exposed entity must not be able to delete a map. (On the test install a voice agent has already started a clean by picking the wrong action.)

### B5. Never exposed

`miIO.restore`; any siid 99 write or action (self-repair, self-checks, pairing, log upload); 6.16; `wifi.info` with arguments; `vendor_lic` outside setup and the debug path; a raw pass-through command on MQTT or `/api`; the R16 switches; camera PIN change; map delete while a task is open; anything on 4/6 beyond R2.

---

## C. The hub becomes part of the add-on

### C1. Decision: one add-on, host network

Reasons:
1. One install, one option page, one setup page. Goal 4 is "as easy as possible"; a second add-on doubles the install and adds an `rt_url` to get wrong.
2. The hub needs the real network. The robot and our p2p client must see each other's real addresses and exchange UDP on ports chosen at run time; the agent must answer from the IP it was asked on; the 8883 router and `device_ip` filters need the true peer IP. A bridged container with a port map does not give that [inferred; the working hub runs on the host network today]. So the hub side needs `host_network: true` whichever way it is packaged.
3. With the vendor programs gone the hub is pure Python, so it runs on aarch64 too and needs no second base image.
4. Robot state is shared in-process: say, assistant and the camera stop depending on a second service being up.

Cost, and how it is paid: on the host network every listener is on the LAN unless it binds or filters. Table C3 is mandatory, and S0 adds a default-deny peer filter to `web.py`.

Rejected: a second add-on in the same repository. It keeps today's exposure of the main add-on unchanged, but it keeps two installs, two versions to match and an HTTP hop for every stream and every spoken sentence.

### C2. Python and the base image

- TLS-PSK in the `ssl` module needs Python 3.13 (`mova_local/hub/mqtt.py` already checks `set_psk_server_callback`). The add-on Dockerfile today takes `python3` from the Alpine under an unpinned `base:latest` and only asserts 3.12. Which Python that gives cannot be checked offline; do not assume.
- Build: `build.yaml` moves to a pinned Home Assistant `base-python` image with Python 3.13 or newer [inferred tag name; verify when building]. Named fallback: the official `python:3.13-alpine` image; then `CMD` runs `python3` directly, and the packaging test checks that `SUPERVISOR_TOKEN` reaches the process without `with-contenv` [inferred].
- The Dockerfile asserts `sys.version_info >= (3, 13)` and `hasattr(ssl.SSLContext, "set_psk_server_callback")`. `ffmpeg` stays.
- Start-up self-test before 8883 listens (as the private hub does with its broker): a loopback client with the right key and cipher `PSK-AES128-CBC-SHA` on TLS 1.2 must connect, and one with a wrong key must be refused. A failed self-test turns real-time video off with one clear line in the setup page; the rest of the add-on runs.
- The broker's context also sets the identity hint the working setup uses (`tx`) [observed in the private broker config; whether the robot needs it: Q3].

### C3. Listeners on the host network

| Listener | Port | Bind | Who may talk |
|---|---|---|---|
| Robot MQTT (TLS) | 19974/tcp | all | `device_*` only from `device_ip` once known (exists). Other client ids only while `integration_api` is on |
| Robot uploads, voice packs, map vault | 19980/tcp | `advertise_host` | `device_ip` only (exists for uploads and packs) |
| Integration API | 13267/tcp | `advertise_host` | new option `integration_api`, default **false**: new users never install Tasshack. The owner's rollback keeps it on until Tasshack's files are removed |
| Web, ingress, streams | 8099/tcp | 127.0.0.1 and the Supervisor network address [inferred, Q6] | default deny in `web.serve`. Class `ha` (streams, extras, class H/M/R routes): loopback and the Supervisor network. Class `ingress` (debug endpoint, class X routes, setup secrets): the ingress proxy's address **only**. Loopback leaves today's `COMMAND_PEERS`: on the host network HA core and every other host-network add-on arrive as loopback. If Q6 shows the proxy cannot be told apart from them, debug and class X stay closed |
| Hub MQTT (TLS-PSK) | 8883/tcp | all | C4 |
| STUN and agent | 20002/udp | one socket per local IPv4 | datagrams only from `device_ip` and from local addresses; forwards only to LAN addresses (exists) |
| Hub HTTP (`/live.flv`, `/talk`, `/talk_live`, `/status`) | 18080/tcp | 127.0.0.1 only | loopback. `rt_url` defaults to it when the built-in hub is on; an external `rt_url` still works |
| DNS (optional, §D3) | 53/udp | `advertise_host` only | LAN sources; listed names only |
| p2p client | UDP, chosen by the OS | `advertise_host` | |

The `ports:` map leaves `config.yaml` (it has no effect on the host network). R11 is met by listening on 19974 directly. Camera URLs in HA become `http://127.0.0.1:8099/...`.

### C4. Port 8883 and other add-ons

Built in, in Python, replacing the private router: accept plain TCP on 8883; if the peer is `device_ip` (or `device_ip` is unset), upgrade the connection with `start_tls` and the PSK context and run the hub broker on it; otherwise, if `hub_passthrough` (`host:port`, `str?`) is set, pipe the bytes to it untouched, else close. The user moves the other add-on's host port once (its own network setting) and points `hub_passthrough` at it. Pre-flight reports 8883 in use and shows this recipe. Nothing about the other add-on is assumed; it only needs to speak TCP.

### C5. What replaces what

| Private hub part | Public replacement | State |
|---|---|---|
| External broker with a PSK file | `hub/mqtt.py` `TxBroker` + `psk_context` | exists, never run against the robot (Q3) |
| Shell responder | `TxBroker.on_publish` | exists |
| STUN and agent script | `hub/stun.py` | exists |
| HTTP server for `/live.flv` | `hub/flv.py` with the xnet puller | exists |
| `/talk`, `/talk_live` | new `hub/talk.py`: same contract as VIDEO §5.6 and EXTRAS §6 (FLV body up to 4 MiB, one speaker at a time, answer `{"ok","result":"sent=N fails=M"}`; chunked upload for live talk), driven by `python -m mova_local.hub.xnet talk` | new |
| Source-IP router | C4 | new |
| Supervisor script | one process: a failed hub part stops the hub parts together and is shown in `/api/state` | new |
| Vendor client programs | none. The `rt_pull` and `xp2p_lib` options and their code paths are removed from `hub/__init__.py` and `hub/flv.py` | removal |

No vendor code, library, key, product key or device name appears anywhere. The licence values are generated per install (§D4).

Publication blocker that arrives with the xnet merge: `tests/data/xntp_replay.json.gz` is a recording from a real home. The repo rule is code-built fixtures only (RULES §5, ENTITIES §7.9). Slice H2 replaces it with a session produced by `tests/xnet_device.py`; the recording stays outside the public tree.

---

## D. Setup for other users

Target: install the add-on from the repository URL, open its page, follow five steps. No LXC, no second machine, no integration to patch, no DNS name for an API.

### D1. First start without options

`advertise_host`, `tls_cert_file` and `tls_key_file` become optional. With no TLS files the add-on starts in setup mode: only the web port, the checks and (if chosen) DNS run; nothing robot-facing listens. Values the setup page manages live in `/data/setup.json` (0600); a non-empty add-on option wins over it. Applying a step restarts the add-on through the Supervisor (`hassio_api`) [inferred], or tells the user to restart it.

Found automatically:

| Value | How |
|---|---|
| `advertise_host` | the host's default-route IPv4 (Supervisor network info, else a routing probe socket); shown for confirmation |
| HA's MQTT broker | `services: mqtt:want` and the Supervisor's service record (host, port, user, password) [inferred]. `mqtt_host` stays as an override |
| DID | first `device_<DID>` CONNECT (exists) |
| `device_ip` | peer address of that CONNECT, offered as "pin this address" with a hint to reserve it in DHCP |
| model, region | from the robot's own topics [inferred: PROTOCOL §4.2], else the defaults |
| Robot's cloud names | from the built-in DNS log when it is on (names only, pattern-matched), else the documented default |

### D2. The certificate (cannot be automated)

Facts: the robot verifies the broker against a vendor root it has pinned (PLAN §4, slice 0). A certificate authority of our own is refused. We must never ship, download, extract or point at vendor keys.

Least painful legitimate flow:
1. The page asks for two PEM files, by upload or by a path under `/ssl`. Uploads go to `/data/tls/` (0600) and are never shown again, logged or included in diagnostics.
2. Offline checks: both parse; the key belongs to the first certificate (`load_cert_chain` fails otherwise); expiry is shown when the standard library can read it. No judgement about where the files came from, and no hint about where to get them.
3. The real test is the robot: the broker starts with the files and the page watches for the CONNECT for 180 s. It tells three outcomes apart from broker counters: no TCP connection from the robot (DNS or firewall), TCP but a failed TLS handshake (the robot refuses this chain), or connected.
4. With only API-less new installs, this chain is used by the robot broker alone.

Honest text for the README and the page: without a chain the robot accepts, the add-on cannot work, and the project cannot supply one.

### D3. DNS

Names (PROTOCOL §1, VIDEO §5.3): the robot's MQTT name, and for real-time video the SDK's MQTT name (contains `<pk>` in lower case), three STUN names and one gateway name. New users do not need the API name.

Two paths, the page offers both:
- **Recipes** (default): copy-paste blocks with the user's real names and `<HA_IP>` filled in, for AdGuard Home, Pi-hole, dnsmasq/OpenWrt, UniFi, OPNsense/pfSense, MikroTik and Technitium (with a TTL note). Exact names only (R10).
- **Built-in DNS** (`dnsd.py`, option `dns: off|on`, default off): answers A queries for the listed names with `<HA_IP>`, answers AAAA for them with no data, refuses everything else, forwards nothing. It is meant for a router that can send one domain or one device to another DNS server. It is not a house resolver, and the page says so. It also logs the names (never the client) the robot asks for, which is how the page learns the shard name and shows "the robot asks for these".

Manual whatever the path: making the robot use that DNS (router or DHCP setting), and blocking the robot's internet access. The block matters for real-time video: the SDK has fallback addresses it uses when DNS fails (VIDEO §5.3).

### D4. Real-time video licence (automated, with consent)

Fact that makes this easy: in the working setup the `tx` product key, device name and secret are values we made up. The robot's SDK logs in to whatever broker DNS gives it, with identity `<PK><DN>` and the decoded secret as the pre-shared key (VIDEO §5.4). Nobody needs an account or a licence from the camera vendor [inferred from the live notes and from the hub accepting one fixed, self-chosen identity; the generate-and-push path itself is untested: Q18].

Flow (page step "Real-time video", optional; near-live clips need none of it):
1. Explain: this replaces the robot's camera licence. While it is replaced, live video in the vendor app will not work. A wrong licence makes the robot's video service restart in a loop (R4).
2. Back up the original: read it from the robot (action 10001/5, piid 1151, VIDEO §5.2 [unverified]) and store the reply object in `/data/secrets/licence_backup.json` (0600). Offer it once as a download for the user's password manager. No backup, no switch. This changes PLAN §6 ("backup shown once, never stored"): a stored copy is what makes a one-click rollback possible; it is the user's own value on the user's own disk, next to `options.json`, and it is never logged or served again. Chosen default (controller, 2026-12-05, after the owner asked not to be asked): store it, 0600, never served.
3. Generate `<PK>` (10 characters, upper-case letters and digits), `<DN>`, and 16 random bytes (like the stock licence, Q4 live 05/12) as `<SECRET>`; store them in `setup.json`.
4. Show the SDK's DNS name for that `<PK>` and wait until the pre-flight DNS check passes for it and the STUN names.
5. Run the PSK self-test (C2), then push the licence (guard R4a, robot docked and idle), then wait for the SDK's CONNECT on 8883 and the first `_sys_xp2p_info`.
6. Rollback button: push the stored backup object (R4a b). Whether the read-back object is accepted as it is has only been done once by hand on the owner's robot (Q4).

The camera PIN: the user must set one in the vendor app before going local and type it into the page (stored as today's `camera_pin`). Setting or changing it locally is [unpinned] and not built.

### D5. Pre-flight checks (page, re-runnable, each can fail)

| Check | Pass means | A failure says |
|---|---|---|
| Python and PSK | 3.13+, self-test right key in, wrong key out | "real-time video unavailable in this image" |
| Ports | 19974, 19980, 8099, and when the hub is on 8883, 20002/udp, 18080; 53/udp when DNS is on: each bound by a test socket before the real listener | which port, and the C4 recipe for 8883 |
| `advertise_host` | it is an address of this host | "not an address of this machine" |
| DNS | a raw query for each name to the resolver the user names (default: the gateway) returns `<HA_IP>`; timeout, wrong answer and "no such name" are reported differently | which name, which outcome |
| Certificate | D2 step 2 | what failed, never a file's content |
| Robot reachable | CONNECT seen; else the D2 step 3 split | "no connection", "TLS refused", "connected" |
| HA MQTT | connect and publish to a test topic | broker refused or not found |
| Entity ids free | the E13 interlock | which integration holds them |
| Video | hub CONNECT age, `xp2p_info` age, one frame pulled | which stage |

Each check has a positive control in its test (a listener we start, a resolver we fake), so "pass" is proven able to fail.

### D6. What stays manual, said plainly

The certificate. Pointing the robot's DNS at the answers. Blocking the robot's internet. Setting the camera PIN in the vendor app. Moving another add-on off 8883. Firmware updates through the vendor app.

### D7. Install path

`repository.yaml` at the repo root, so the repository URL can be added to the add-on store. The add-on folder must contain the code when the Supervisor builds it; the published branch therefore carries a copy of `mova_local/` under `addon/` (made by a release script, checked by the packaging test), and the "copy the folder yourself" step leaves the README. Prebuilt images are a later option and need their own go.

---

## E. Slices

Rules: tests are written red first, with the existing fakes and code-built fixtures only. A slice touches only its owned files. Shared files have exactly one owner: S0 before the parallel work, W after it. Live tests are short, robot docked unless stated, end with stop then dock, and stop on any state outside the expected set.

### Serial first

**S0. Seams and guard (1.5 h).**
Owns: `guard.py`, `tables.py`, `THIRD_PARTY_NOTICES.md`, `config.py`, `addon/config.yaml` (options and schema only), `broker.py`, `robot.py`, `discovery.py`, `commands.py`, `web.py`, `store.py`, `tests/test_guard.py`, `tests/test_config.py`, `tests/test_broker.py`, `tests/test_web.py`, `tests/test_debug.py`, `tests/conftest.py`, `tests/test_seams.py`.
- Guard B2 with its tests.
- Every phase-2 option declared once (`integration_api`, `hub`, `hub_passthrough`, `dns`, optional TLS and `advertise_host`), `config.yaml` kept flat.
- Provider seam: `discovery.py`, `commands.py`, `robot.py` and `web.py` take a list of providers. A provider is an object with: `poll` (property pairs added to the `ENTITY` block), `configs(ctx)` (component, suffix, config), `states(ctx)` (suffix → state, attributes, available), `commands` (topic suffix → handler), `send_commands` (name → handler), `routes` ((method, path) → (handler, peer class)). `ctx` gives the property cache, the map model, and one `call()` that goes through the existing rate limiter and `robot.call` with the `INTERNAL` origin. Existing entities are not moved onto it.
- `web.serve`: default-deny peer filter (C3), peer classes `ingress`, `ha`, `robot`. Loopback is in `ha`, not in `ingress`.
- `broker.py`: non-robot client ids refused when `integration_api` is off; counters per peer for "TCP accepted" and "TLS handshake failed" (D2 step 3); a callback with the peer address of the first robot CONNECT (D1).
- Offline: a dummy provider's switch appears in the config set, its state follows the cache, its command reaches the fake robot once, a retained command does nothing, its route answers 403 to a LAN peer. A loopback peer gets 403 on the debug endpoint and on a class `ingress` route; the ingress proxy address gets through. The broker counts a plain-TCP peer that fails the handshake. All other 0.1.9 tests still pass.
- Live: none (0.1.9 behaviour unchanged; one start and one room clean as a smoke test with W).

### Parallel (after S0)

Order inside the map group: F4 publishes its interface (function names and return shapes, in the module docstring) first; F5, F6 and F7 build against it; F8 builds against F5's routes. Everything else is independent.

| # | Slice | Owns | Offline acceptance (red first) | Live test | Hours |
|---|---|---|---|---|---|
| F1 | Settings: A1, A2, A3 | `settings.py`, `tests/test_settings.py` | Table test: every row's read (plain, 4.50 key, 4.22 bit) and exact write; bit write keeps the other bits; 4.23 byte writes keep the other bytes; existence rule (value, `code -1`, missing key); availability rows; a write while unavailable sends nothing; `HH:MM` validation | Read-only first: which rows exist. Then child lock, volume, DND switch and times, one 4.50 switch, one 4.22 bit: change, read back, restore | 1.5 |
| F2 | Station buttons, clear warning, reset buttons, A8 sensors | `station.py`, `tests/test_station.py` | Exact 4/4 values; reset buttons disabled by default, one press per 60 s, the old value logged; self-repair has no entity and no route; sensor name tables | Dust-bag drying start and stop; station cleaning once; no reset until a part is really replaced | 1 |
| F3 | Tasks: A4 | `tasks.py`, `tests/test_tasks.py` | Exact 4/1 payloads; bounds, counts, unknown keys and booleans refused; shortcut list from a code-built 4.48; fast mapping has no MQTT path | One small zone clean, one spot, one `goto`, then stop and dock; a shortcut if one exists | 1.5 |
| F4 | Map model: tail decode for A5, A6 | `mapdata.py`, `tests/test_mapdata.py` | From code-built tails: zones, walls, carpets, obstacles (14-string entries), cleanset, sequence, saved-map list, recovery list; unknown keys ignored; nothing raises | Print key names (never values) of the stored saved map and one live frame; fill the [unpinned] shapes from that | 1.5 |
| F5 | Map edits and vault: B3, B4, A5 | `mapedit.py`, `mapvault.py`, `uploads.py`, `tests/test_mapedit.py`, `tests/test_mapvault.py` | Each class R builder gives the exact JSON and records its inverse; full-set rule for `vw`; class X builders only produce params when given a ticket; vault copies on upload, never overwrites, prunes to 20; `/mapvault/` serves only issued names to `device_ip`; backup wait: success, timeout, status error | Q2 then Q1, then one rename and undo | 2.5 |
| F6 | Per-room settings, order, visibility, floor | `rooms.py`, `tests/test_rooms.py` | `customeClean` always carries every room; a change to one room keeps the others; order with a hidden room; refused when customised cleaning is off | With customised cleaning on: change one room's suction and back; set an order and clear it | 1 |
| F7 | Gallery: obstacle photos, recovery and history maps, Wi-Fi map, saved maps | `gallery.py`, `tests/test_gallery.py` | Obstacle list from a tail; a photo is requested once and served from the cache after; an encrypted history file gives "not available", never a broken image; saved-map list from a code-built `/9` | One obstacle photo after a clean; the saved-map picture for each map | 1.5 |
| F8 | Map page (ingress): view, R edits with undo, X edits with typed confirmation | `mova_local/ui/map.*`, `tests/test_ui_map.py` | Static checks: no external URL, no inline secret; the page's API calls match F5's routes; the X form sends the typed name | Rename, draw and delete a no-go zone, undo both | 2 |
| F9 | Schedules: room and zone entries, DND tasks if Q9 says so | `extras.py`, `tests/test_extras.py` | Encode equals decode for room and zone entries; whole-house behaviour unchanged; five backups rule still holds | Create, toggle, delete one room schedule | 1 |
| H1 | Hub in-process: self-test, identity hint, 8883 sharing, `/talk`, `/talk_live`, `start_embedded()`; vendor paths removed | `hub/__init__.py`, `hub/__main__.py`, `hub/mqtt.py`, `hub/flv.py`, `hub/stun.py`, `hub/talk.py`, `hub/router.py`, `tests/test_hub.py`, `tests/test_hub_talk.py` | Self-test passes with the right key and fails with a wrong one (skipped below 3.13, and the skip is named in the run summary); robot peer gets PSK, another peer is piped to a fake upstream byte for byte, no upstream means closed; `/talk` size, lock and FLV checks; STUN drops a datagram from a non-LAN, non-robot source | Q3 | 2 |
| H2 | Fixture hygiene | `tests/data/`, `tests/test_xnet.py`, `tests/xnet_device.py` | The recorded session is gone from the tree; the same assertions run on a session built by the fake device; id and address grep over `tests/` is 0 after a positive control | none | 0.5 |
| H3 | Packaging: base image, host network, repository file, release copy | `addon/Dockerfile`, `addon/build.yaml`, `addon/README.md`, `repository.yaml`, `tools/release.sh`, `tests/test_addon_packaging.py` | Dockerfile asserts 3.13 and PSK; no `ports:` key, `host_network` true, `hassio_api` and `services` present (red until W); the release copy equals `mova_local/` | Build on the HA host; Q6 | 1 |
| O1 | Pre-flight checks and auto-discovery | `preflight.py`, `tests/test_preflight.py` | Each check of D5 passes and fails against a fake (taken port, wrong DNS answer, timeout, mismatched key) | Run all checks on the live install: all pass | 1 |
| O2 | Built-in DNS | `dnsd.py`, `tests/test_dnsd.py` | A for a listed name; no data for AAAA; refusal for any other name; malformed and oversized packets dropped; names logged, clients not | Query it from another machine; Q6 for port 53 | 0.5 |
| O3 | Setup state and flows: files, certificate, licence backup, generate, switch, rollback | `onboard.py`, `tests/test_onboard.py` | `setup.json` and secrets are 0600 and never appear in `/api/state` or logs; no switch without a backup; generated values pass R4; the pushed params equal the stored ones byte for byte; rollback pushes the backup object unchanged; certificate upload rejects a mismatched key | Q4 (read and compare only), then Q18 | 2 |
| O4 | Setup page | `mova_local/ui/setup.*`, `tests/test_ui_setup.py` | Static checks as F8; every step maps to an O1 or O3 route; recipes contain the names given, nothing hard-coded | Walk the page on the live install in read-only mode (all green) | 1.5 |

### Serial last

**W. Wiring and docs (1.5 h).** Owns `__main__.py`, `camera.py`, `say.py`, the packaging keys of `addon/config.yaml` (`host_network`, no `ports`, `hassio_api`, `services`, version), `README.md`, `docs/RULES.md`, `docs/VIDEO.md`, `docs/PLAN.md`, `pyproject.toml`, `tests/test_main.py`. Setup mode; providers registered; embedded hub and DNS started and stopped in order; `rt_url` default; the per-listener binds of C3; RULES gains R13 to R16 and R4a. Offline: start with empty options opens only the web port; with TLS files every C3 listener binds as listed; stop order unchanged; H3's packaging assertions on those keys turn green here (they are written red in H3 and stay red until W). Live: the cut-over below.

**Cut-over on the owner's install (1 h plus his time).** Stop the private hub add-on (keep it installed), keep its DNS as it is (same host), update the add-on, set `hub` on with the existing licence values imported into `setup.json`, then change every consumer of the old add-on host name to loopback: the two generic cameras, the stream entries of the go2rtc file, and the `rest_command` URLs of the extras, say and assistant packages. Done means a grep for the old host name over the HA config returns 0, after a positive control. Check: robot CONNECT, entities equal, real-time frame, one say, one extras call. Rollback: previous add-on version, start the private hub, restore the edited files from their backups.

Total: about 25 agent hours (S0 1.5, parallel 22, W 1.5), plus live tests and the owner's time. Basis: ENTITIES.md was estimated at 26 agent hours for nine slices and went from "not started" to live in one evening, so these figures are the first instinct divided by about three. Critical path: S0 → F4 → F5 → F8 → W, about 9 hours of wall clock with five or six agents in parallel. The live tests, not the code, set the calendar: Q1 to Q3 and Q6 each need the robot docked and the owner near it.

---

## F. Open questions only a live robot can settle

| # | Question | How to settle it safely |
|---|---|---|
| Q1 | Does the robot restore a map from a plain-HTTP URL on our upload port (6.10)? | After Q2. Rename one room (reversible by hand), restore the backup taken before the rename, check the old name is back. Docked, idle. If the robot refuses the URL, class X map edits stay hidden |
| Q2 | Does action 6/3 make the robot upload a new recovery archive with nobody asking, under which object name, and does it replace an older one? | Read 6.9 and 6.14, send 6/3 once, watch the upload log (names only) and the vault. No map change involved |
| Q3 | Does the robot's SDK complete the PSK handshake with Python's `ssl` (cipher, identity hint)? | Start the built-in hub on 8883 with the private hub stopped; expect CONNECT within 3 min. Rollback: start the private hub again. The self-test is the offline control |
| Q4 | Shape of the licence read (10001/5, piid 1151) and whether pushing it back unchanged restores the original | The owner already holds a backup in his password manager. Read and compare field names with it first (no write). Exercise the rollback only when the owner asks for it |
| Q5 | Merge, split, delete, temporary-map actions on this firmware | Only after Q1 passes, each preceded by a vault backup, on a second map made for the test with multi-floor on. Never on the only map |
| Q6 | On the host network: which address the ingress proxy connects to and from, and how HA core's own calls arrive; whether the `supervisor` name still resolves (E13 fails closed, so a miss removes every entity) and the MQTT service host is reachable; whether 53/udp on `advertise_host` is free on HAOS | H3 live build under a test slug, robot untouched: log the peer of one ingress request and of one `rest_command`; one Supervisor call; one MQTT connect; a bind test for 53 |
| Q7 | Are this robot's history-map files encrypted? | Offline, no robot call: does a stored history file decode with `frames.decode`, and do stored 4.1 events carry a `,` in piid 9? |
| Q8 | Can the camera PIN be set locally? | Not tested: a wrong PIN state can lock the camera with no local way back. Phase 3 builds only the change of a known PIN (1102 then 1101, at most 2 failed tries, then a latch); setting a first PIN, removing it and forgot-PIN stay manual. T5 passed live 06/12: a known PIN changed and changed back |
| Q9 | DND: simple (5.1 to 5.3) or task list (5.4)? Off-peak: 3.3 shape | Read-only: read the four properties and 3.3, compare with A3 |
| Q10 | Zone and spot cleans while CleanGenius is on: does the robot need it off first? | One 1 m zone with it on. If refused, add Tasshack's off-and-restore step |
| Q11 | Fast mapping with multi-floor off: does it replace the saved map? | Not tested on the only map. Only after Q1 passes, with a backup |
| Q12 | Which properties of A1 and A2 the robot pushes on change | Read-only: push log during the live test of slice F1 |
| Q13 | The SDK's MQTT name on other regions | Cannot be settled with one robot. The built-in DNS log shows the name a robot asks for; the page uses that |
| Q14 | Do the R16 properties exist on this robot? | Read-only read of each. Absent: nothing to do. Present: still never written |
| Q15 | Two video pulls at once; intercom end during a live view (EXTRAS §11 items 5 and 6) | Pulls: resolved, the hub shares one (VIDEO §5.6). Intercom end: as listed there; needed before live talk and a viewer may overlap |
| Q16 | Consumable resets | When a part is really replaced: one press, check percent and hours |
| Q17 | Draining and station cleaning values on this station (`"7,1"`, `"5,1"`) | One press each, docked, with someone at the station; `stop` must end it |
| Q18 | Does a freshly generated licence work end to end (D4 steps 3 to 5)? The cut-over only imports the values that already work | After Q3. Generate new values, add the DNS name for the new `<PK>`, push, expect the SDK CONNECT and a frame. Rollback: push the known-good current values again (they are in `setup.json` and in the owner's password manager) |
