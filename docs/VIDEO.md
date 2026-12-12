# mova-local: camera and local video hub (clean-room spec)

Conventions, evidence tags, and placeholders: see `PROTOCOL.md` §0. Extra placeholders here: `<PIN>` the camera PIN set in the vendor app; `<PK>` / `<DN>` / `<SECRET>` the Tencent product key, device name and base64 device secret the user chooses for the local licence; `<HUB_IP>` the host that runs the local Tencent hub.

All camera control goes over the robot MQTT link as `action` calls on siid 10001 (PROTOCOL.md §4.3). Video bytes never pass the robot MQTT broker.

## 1. Paths and status

| Path | Latency | Needs | Status |
|---|---|---|---|
| Near-live clips (`aiReport` → HLS) | about 15-25 s, about 55 % coverage | PIN only | works [unverified] |
| Real-time (Tencent xp2p, licence `tx`) | real time, 864x480 at 15 fps plus AAC | licence switch, local Tencent hub, proprietary Tencent client library | works [unverified] |
| Photos (`takephoto` + upload) | on demand | PIN, RSA key exchange to decrypt | works by hand [unverified] |

Dead ends, do not retry:
- The robot's own HTTP-FLV port (TCP 34567) segfaults on a plain LAN request, even when the SDK is online [unverified].
- Alibaba Link Visual (licence `ali`) needs the vendor cloud [unverified].

## 2. Prerequisites
- One-time camera activation in the vendor app while on the real cloud (sets the PIN). Afterwards 10001.11 reads `{"vendor":"ali","initStatus":1}`, and that survives the move to the local cloud [unverified].
- Read the current vendor with `get_properties` 10001.11 [unverified].

## 3. Session, PIN and common shapes

- Session: 32 lowercase hex characters, new per viewing session; any unique MD5 works [observed]. Every siid 10001 action value is a JSON string that includes `"session": S`.
- PIN unlock: action 10001 aiid 4, `in:[{"piid":1102,"value":"{\"oldcode\":\"<sha256 hex of PIN, lowercase>\",\"lazymode\":0,\"session\":\"S\"}"}]` [observed]. A good PIN answers code 2 [unverified].
- Other piids on aiid 4 (access-code state 1100, set/verify/reset 1101-1104) exist but are not needed [unverified].
- Camera operations: action 10001 aiid 1 with one of these piids [observed]:

| piid | Operation | Value |
|---|---|---|
| 1 | monitor start/end (real time) | `{"operType":"monitor","operation":"start"\|"end", ...}` |
| 4 | aiReport clip record | `{"operType":"aiReport","operation":"start"\|"interupt","filename":"<name>"}` |
| 5 | take photo | `{"operType":"takephoto","operation":"start"}` |
| 6 | keep-alive | `{"operType":"keep_alive"}` |

## 4. Near-live clips → HLS

### 4.1 Clip loop
The loop runs while viewers poll. Constants [observed]:
| Constant | Value |
|---|---|
| clip length | 10 s |
| frame rate | 15 fps |
| playlist window | 6 segments |
| idle stop | 45 s after the last playlist or segment request |
| end operation | `interupt` (vendor spelling) |
| gap after a clip ends | at least 6 s |

1. On loop start: delete old segments, reset the playlist, run one PIN unlock [observed]. Fail at once if no PIN is configured.
2. For each clip:
   1. Wait until 6 s have passed since the previous clip ended [observed].
   2. Pick a fresh name `lv<ms timestamp>`. Never reuse a name.
   3. PIN unlock again. Without it, clips after the first came back -2 [observed].
   4. Send aiReport `start` with `filename`.
   5. Sleep 10 s.
   6. Send aiReport `interupt` with the same `filename`, and note the end time [observed].
   7. After 0.3 s, ask the robot to upload the clip: action 4/6, `in:[{"piid":10,"value":"{\"name\":\"/data/log/ai_record/<name>.h264\",\"object\":\"live_<name>.h264\",\"pwd\":\"\"}"}]`. A non-zero `code` fails the clip [observed].
   8. The robot asks `oss_upload_url` (PROTOCOL.md §5), then PUTs to `/upload/camera/live_<name>.h264`. Wait for the file:
      - give up when no `.part` appears for 10 s;
      - give up when the `.part` stops growing for 15 s;
      - give up after 90 s in total
      [observed].
   9. Trim everything before the first `00 00 00 01 67` (SPS); clips start mid-GOP. Count frames as NAL units of type 1 or 5. Duration = frames / 15. Zero frames fails the clip [observed].
   10. Remux the raw H.264 to an MPEG-TS segment with generated timestamps (frame N at  s) and a running output offset, so segments join up. ffmpeg works: input format `h264` at 15 fps, video copy, a timestamp bitstream filter, output `mpegts` with `-output_ts_offset` [observed].
   11. Delete the uploaded clip, add the segment, drop the oldest beyond 6 [observed].
3. A failed clip: log it, send `interupt` for the current name if one is open, wait 2 s, continue [observed].
4. On loop exit, never leave the robot recording: send `interupt` if a clip is open [observed].

### 4.2 Why these values [unverified]
- `stop` makes a post-stop job move and tar the `ai_record` folder 0-5 s later, which races our upload (-2, or code 0 with no PUT). That gave about 50 % good clips. `interupt` skips the job: 14/14 and 9/9 good clips in tests.
- A 2 s gap failed and made the robot stop answering for about 30 s.
- Each aiReport `start` wipes `/data/log/ai_record/`. A clip auto-stops at 20 MiB. Recording needs monitor state 0, so it cannot run while a real-time session is open [unverified]. Make the two features mutually exclusive [inferred].
- The upload deletes the robot's copy of the clip. That is wanted here: clips are throwaway.

### 4.3 HTTP endpoints (add-on web port 8099)
- `GET /api/live/index.m3u8`: mark a viewer hit and start the loop if needed. A new loop drops the segments of the last one, and a loop that stops on failed clips drops its own, so the playlist never lists an old clip as live. If there are no segments yet, wait up to 25 s for the first one; if none comes, answer 503 with the error. Return an HLS v3 playlist with `TARGETDURATION` = longest segment + 1, `MEDIA-SEQUENCE` = index of the first listed segment, and one `EXTINF` per segment [observed].
- `GET /api/live/s<N>.ts`: mark a viewer hit and serve the segment as `video/mp2t`, or 404 [observed].
- `GET /api/live/status`: `{"running", "segments", "seq", "error"}` [observed].

## 5. Real-time video (Tencent xp2p, fully local)

### 5.1 Parts
1. Robot: switched to vendor `tx` with our own licence (§5.2). Its Tencent SDK (`vm_tx`) then connects to the local hub instead of Tencent.
2. Local Tencent hub on `<HUB_IP>`: a TLS-PSK MQTT broker, a responder, a STU server and an HTTP-FLV server (§5.3-5.6).
3. An xp2p client: our own (`mova_local.hub.xnet`, stdlib only), or a user build of the C wrapper around Tencent's proprietary app-side library, which is never shipped (§5.6).
4. The add-on drives the robot's encoder (PIN, monitor start, keep-alive, end) and proxies the FLV to HA (§5.7).

The hub can run beside the add-on (separate container or host, amd64) or inside it. The reference has an optional TLS-PSK broker in its image, but its live setup used a separate host [observed].

### 5.2 Licence switch (robot)
1. Back up the current (Ali) licence first: action 10001 aiid 5 piid 1151 reads it [unverified]. Store it in the user's secret store, never in the repo or a log.
2. Push the new licence: raw method `vendor_lic` on `/ctrl/<DID>/` with `params = {"vendor":"tx","productKey":"<PK>","deviceName":"<DN>","deviceSecret":"<SECRET>"}`. No reply is normal [unverified].
3. The push always overwrites the licence file. The switch takes effect within 3-6 s, without a reboot [unverified].
4. Rollback: push the saved licence object (`vendor: "ali"`) the same way. The robot may need a restart to come back fully to Ali [unverified].
5. Validation is the add-on's job: the firmware does not check `tx` fields, and a missing or empty field sends `vm_tx` into a crash loop about every 12 s [unverified]. Refuse to send unless all four fields are non-empty and `<SECRET>` is valid base64.
6. `vm_tx` also needs the robot's region and IoT flag files intact (they are exactly `eu` and `dmiot`); if they are missing it crash-loops [unverified]. This is one reason for the pull rules in RULES.md.

### 5.3 DNS and firewall for the robot's Tencent SDK [unverified]
Point these names at `<HUB_IP>`:
| Name | Port | Purpose |
|---|---|---|
| `<pk lowercased>.ap-bangkok.iothub.tencentdevices.com` | TCP 8883 | SDK MQTT |
| `stun.iotcloud.tencentiotcloud.com`, `stun.iotcloud.tencentdevices.com`, `iot-stun.tencentiotcloud.com` | UDP 20002 | STUN |
| `ap-singapore.gateway.iotvideo.tencentcs.com` | 443 | gateway; its TLS fails locally. The V50's SDK only logs that; some models need it (§5.8) |

- The SDK has hard-coded fallback IPs for its MQTT host (listed in . Block them at the firewall.
- Allow robot → `<HUB_IP>`.
- An offline `vm_tx` retries every 120 s quietly [unverified].

### 5.4 Hub MQTT broker and responder [observed]
Broker:
- MQTT over TLS 1.2 PSK on 8883. Cipher `PSK-AES128-CBC-SHA` at least.
- PSK identity = `<PK><DN>` (concatenated). PSK = base64-decode(`<SECRET>`), as hex in a mosquitto `psk_file`.
- The identity is used as the username. Anonymous access only on a loopback listener for the responder.

Responder (subscribes on loopback):
| Robot publishes on | Reply topic | Reply payload |
|---|---|---|
| `$sys/operation/<PK>/<DN>` | `$sys/operation/result/<PK>/<DN>` | `{"type":"get","time":<s>,"ntptime1":<ms>,"ntptime2":<ms>}` |
| `$thing/up/<kind>/<PK>/<DN>` with method `get_status` | `$thing/down/<kind>/<PK>/<DN>` | `{"method":"get_status_reply","clientToken":<echo>,"code":0,"status":"success","data":{"reported":{},"control":{}}}` |
| `$thing/up/<kind>/<PK>/<DN>`, any other method `m` | `$thing/down/<kind>/<PK>/<DN>` | `{"method":"<m>_reply","clientToken":<echo>,"code":0,"status":"success"}` |

- Capture: whenever a payload carries `"_sys_xp2p_info": "<value>"` (a property report, format `XP2P<base64>%<sdk version>`), store the latest value atomically (temp file, then rename). Live 06/12: the robot reports once per hub session and not again while the session stays open; video still played 5.8 h after the report, so the address does not expire on that time scale.
- Parse JSON properly; the reference scripts use `sed`. Keep the PSK on tmpfs or in an encrypted credential, never on disk in clear [observed].

### 5.5 STUN / agent server, UDP 20002 [observed]
- Classic RFC 3489 STUN:
  - Request: type `0x0001`, a 20-byte header (the transaction id starts with `0x12213443`), and optionally a CHANGE-REQUEST.
  - Reply: type `0x0101`, the request's bytes 4-19 echoed, then three 8-byte IPv4 attributes: MAPPED-ADDRESS (1) = sender, SOURCE-ADDRESS (4) = ours, CHANGED-ADDRESS (5) = ours.
  - Answer every request the same way, so both peers see "full cone". No auth.
- Forward: a datagram of 28+ bytes starting `06 fc` carries:
  - destination port in bytes 2-3 (big-endian) and destination IPv4 in bytes 4-7;
  - send `pkt[0:2] + pkt[8:]` to that destination, from the socket that destination last used for STUN (default: the receiving socket).
- Bind one socket per local IP. Replies must leave from the IP the peer sent to.
- The robot and the client must use the same agent IP. A private LAN IP works when both use it [unverified].
- Self-check: `stun_local.py test` asserts a 56-byte reply and the forward rewrite [observed].

### 5.6 xp2p client and FLV server
Our client, `python -m mova_local.hub.xnet` [observed; runs against the robot since 2026-12-05]:
- `live <xp2p_info> <agent_ip[:port]> [<PK> <DN>]`: `pull`, plus talk on the same connection; the hub's `/live.flv` runs this one. The robot seems to answer one connection at a time [inferred from the 08/12 run: with a pull running, the `talk` client ended with `sent=0 fails=0` after 10 s, which is its wait for the voice status, and second pulls stalled], so talk during video does not use `talk`. Each job on stdin is a u32 length and one whole FLV; its audio tags go out paced by their timestamps as chunks of a `POST /ipc.p2p.com/voice` on a new stream, and one line `talk sent=N fails=M status=C` comes back on stderr. This follows Tencent's client, run on 08/12 in a container with no network against the fake robot of `tests/xnet_device.py`, with `startAvRecvService` and two `runSendService` rounds in one `startService`: keepalive, video and each voice request took stream ids two apart in that order (3, 5, 7, 9, 11 in one run; 2, 4, 6, 8, 10 in another, where the first was a keepalive it closed at once), each voice stream ended with a frame of type 4 and no payload and no end chunk, and the video went on through both talks. Ours: voice on 7, 9, ... after the video's 5, closed with type 4 after a 1.5 s tail. On the robot (08/12, 0.3.11) talk sent this way played with `status=200` while the video went on.
- `pull <xp2p_info> <agent_ip[:port]> [<PK> <DN>]`: FLV on stdout, logs on stderr; stops when stdout closes, on SIGTERM/SIGINT, when the robot ends the stream or after 15 s without data. `talk <xp2p_info> <agent_ip[:port]> <file.flv|-> [<PK> <DN>]`: sends each FLV audio tag (paced by its timestamp for a file, as read for `-`), prints `sent=N fails=M`, exits 1 if any failed. `<PK> <DN>` default to `$XNET_PRODUCT_ID` / `$XNET_DEVICE_NAME`.
- `xp2p_info` = `XP2P` + base64(byte-pair-swapped AES-128-CTR(peer name)) + `%` + SDK version; key and initial counter are the two halves of hex(HMAC-MD5(key=`<DN>`, msg=`<PK>`)). The peer name is base62 of 12 bytes: the robot's agent address and its own address (u16 port + IPv4 each). It is also the HTTP host `<peer>.xnet`.
- Handshake (`06 fc` datagrams, TLVs; layout in `hub/xnet/wire.py`): STUN to the agent, then offers 0431 (via the agent, aimed at the robot's agent), 0405 (direct) and 04ff (via the agent, aimed at the robot). The robot answers 0432/0404 through the agent; the client sends 0401 direct, the robot answers 0405/0402, the client confirms with 0403 through the agent.
- Transport (xntp): data 0501 (37-byte header: packet id, content id, confirm, round, timestamps, RTT, flags), ACK 0502 (echoed timestamp, delay, receive rate, loss rate, then a run-length map of received/missing packet ids), close 0504. The receiver holds back the newest three packets while they are recent and answers on its RTT timer, on each new sender round and on each new loss event; a sender resends missing content under a new packet id. Ordered bytes carry frames `u32 stream, u32 len, u8 type` (1 body, 2 head, 3 end): stream 3 is a keepalive `POST /ipc.p2p.com/keepalive`, stream 5 the request (`GET /ipc.p2p.com/ipc.flv?action=live&channel=0&quality=standard&_crypto=off...` or chunked `POST /ipc.p2p.com/voice?channel=0&_crypto=off...`), `_sig` = md5 hex of `<PK>/<DN>`. Responses are chunked HTTP/1.1.
- Against the robot (2026-12-05): live FLV 864x480 within about 5 s, and talk sent=33 fails=0. Offline: fed a recorded robot session, the receiver delivers the same FLV as the recording and sends 722 of the SDK client's 750 ACKs unchanged (the others flip on tens of microseconds of timer latency). In containers with no network, Tencent's own client and a fake robot built on this code exchanged byte-identical audio (its sender, our receiver) and FLV (our sender, its receiver) with 5-20 % of packets dropped; some of its runs stalled at start-up, before any request, which is not explained yet.

- FLV server (ours) [observed]:
  - `GET /live.flv`:
    - return 503 if no `_sys_xp2p_info` is stored yet;
    - otherwise join the running puller (our client), or start it, and wait for a keyframe: 502 if none within 18.5 s;
    - then `200 video/x-flv`, `Cache-Control: no-cache`, streamed until either side closes. A viewer starts with the FLV header, the codec configuration and the tags since the last keyframe; one that falls 96 tags behind is dropped;
    - when the last viewer leaves, terminate the puller, kill it after 5 s. A viewer who comes meanwhile waits for a new one.
  - One puller for all viewers, because the robot sends to one pull at a time: with two at once the other ends with `reason=stalled` [observed on the V50 and the r9419h]. HA opens several by itself (HLS and go2rtc side by side).
  - `GET /status`: `{"xp2p_info": bool, "age_s": <seconds since last report or null>}`.
  - A source-IP allowlist is hard-coded today. Make it configurable.
- Supervisor (ours, plus a systemd unit with an encrypted PSK credential): starts all four processes and exits non-zero if any one exits, so the service manager restarts the set [observed].

### 5.7 Robot encoder control and viewer counting (add-on) [observed]
- The Tencent SDK alone does not start video. The add-on must start the encoder.
- Endpoint `GET /api/live/rt.flv`:
  - 404 if the hub URL or the PIN is not configured;
  - otherwise open a viewer and proxy the hub's `/live.flv` in 64 KiB chunks (connect timeout 5 s, read timeout 20 s, no total timeout);
  - upstream non-200 → 502;
  - always close the viewer when the response ends (shielded from cancellation).
- Open (under a lock):
  1. `viewers += 1`. If that is not the first viewer, return.
  2. New session. PIN unlock.
  3. Monitor start: aiid 1 piid 1 `{"operType":"monitor","operation":"start","token":"<non-empty>","channelId":"<non-empty>","encryptionKey":"<non-empty>","session":S}`. Locally the three values are unused, but they must be non-empty.
  4. Start the keep-alive task.
  5. If step 2 or 3 fails, `viewers -= 1` and fail. Otherwise later viewers would skip the start.
- Keep-alive: every 20 s send aiid 1 piid 6 `{"operType":"keep_alive","session":S}`. A healthy reply has `out[0].value == "ok"`. Log anything else.
  - The robot drops the session 61 s after the last message carrying it. Piid 1 answers `fail` to anything but a monitor start/end [unverified].
- Close (under a lock): `viewers -= 1`. If it reaches 0: cancel the keep-alive and send aiid 1 piid 1 `{"operType":"monitor","operation":"end", <same extra fields>, "session":S}`. Log failures, don't raise.
- Measured: HA snapshot 3.6 s; first HA HLS segment after 8.8 s; 70-85 s continuous viewing; start/end pairs clean [unverified].
- Each add-on rebuild or restart drops the robot's MQTT link for about 30 s [unverified].

### 5.8 Local gateway (option `hub_gateway`)
Some robots will not start video until their SDK reaches the Tencent gateway (`ap-singapore.gateway.iotvideo.tencentcs.com`, HTTPS): the Dreame X50 Ultra EU does this ([PR #13](https://github.com/JustAnotherPU/mova-local-ha/pull/13)). The SDK has a plain-HTTP gateway mode, and the hub can switch it to that mode and answer it. Found in the V50's SDK (2.4.50) and run in an emulator with no network [observed]; not yet run on an X50.
- `hub_gateway: on`: 2 s after the SDK's first time request (`$sys/operation`), the hub publishes `{"method":"configureP2P","clientToken":"mova-local","params":{"gatewayhost":"<HUB_IP>","gatewayprotocol":"http"}}` on `$video/down/service/<PK>/<DN>`, once per connection. The SDK answers `configureP2PReply` (code 0) on `$video/up/service/<PK>/<DN>`.
- Never send it in the same burst as the SUBACK: the V50's `vm_tx` then segfaults on every start (its handler runs before its own setup is done) [observed in the emulator].
- The SDK saves the setting (`/data/image/upload/tc_iot_video_cfg.conf` in the emulator) and uses it again after a restart, before it connects to MQTT [observed in the emulator; on the robot: unverified].
- It then POSTs to `<HUB_IP>` port 80 (always 80 in this mode). Bodies are base64 of AES-128-CBC (key = the first 16 characters of the device secret text, IV = sixteen ASCII `0`, zero padding). `X-TC-Signature` is an HMAC-SHA256 with the device secret text; the hub refuses a bad signature (401) and, with `device_ip` set, any other sender (403).
- The hub answers 200 `{"RequestId","Payload"}`: `/v1/ntp` gets the time, `/v1/config/p2p` gets the same setting back (without it the SDK goes back to the Tencent gateway), `/v1/p2p/report` gives the hub the robot's xp2p info, and every other path gets no Payload, which the SDK takes as success.
- `hub_gateway: reset` sends empty params instead, and `/v1/config/p2p` answers an empty Config. The SDK takes either, and on its next start calls the Tencent HTTPS gateway again [observed in the emulator]. The add-on remembers when the robot took the `on` setting (`/data/hub_gateway_on`), so `off` also sends the reset until the robot takes it. Before taking a robot back to the vendor cloud, uninstalling the add-on or changing the hub's IP: set `reset` (or `off`) and let the robot connect once (log line `gateway setting taken by the robot`).
- A robot that needs the gateway before its first MQTT connection: let it reach the Tencent gateway once, so it connects to the hub and takes the setting, then block it again [inferred].
- Port 80 must be free on the host. If it is busy, the hub runs without the gateway, does not send the `on` setting (so the robot is never pointed at a closed port), and its status line says so. A reset still goes out over MQTT.
- The plain-HTTP mode is weaker than the HTTPS it replaces: requests are signed, but the SDK does not authenticate replies and the IV is fixed. Someone on your LAN who can see the traffic could replay an old time reply to the robot. The hub refuses replayed `/v1/p2p/report` requests.

## 6. Photos (optional feature) [unverified]
1. Vendor init (aiid 7 piid 11 `{"session"}`), then PIN unlock.
2. Take photo: aiid 1 piid 5 `{"operType":"takephoto","operation":"start","session":S}`. Returns `/data/image/upload/<ts>.jpg`.
3. The robot at once moves the photo to `/data/fileManage/<ts>.jpg` and encrypts it (AES-256-CBC). It is then an album file: fetch it as RULES R22 and `album.py` do (non-empty pwd, the robot keeps it). An empty `pwd` would delete it, and the guard refuses that.
4. Decrypt:
   - key = UTF-8 of the MD5 hex of the 16-character key from the RSA exchange (action 14/1 piid 5 with a base64 DER RSA-1024 public key; reply OAEP-SHA1);
   - IV = a constant of the robot's firmware. Not in this repository (R6): the user supplies it as the option `album_iv`.
- The old path `/data/image/upload/<ts>.jpg` answers -2 because the file has already moved.

## 7. HA side
- Real time: a generic camera with stream source `http://<addon host>:8099/api/live/rt.flv` [unverified].
- Near-live fallback: a generic camera with stream source `http://<addon host>:8099/api/live/index.m3u8` [unverified].
- Both are set up by the user (or by the add-on's docs). The add-on does not create camera entities itself.

## Running the hub

Near-live clips need only `ffmpeg`. Real-time video also needs the hub: turn on the `hub` option, or run it alone with `python -m mova_local.hub`. The hub has its own client for the robot's peer-to-peer video (`mova_local/hub/xnet`, no vendor library).

The hub listens on port 8883. If another add-on already uses that port, move it to another host port and set `hub_passthrough` to `host:port`; the hub then forwards that add-on's clients to it.
