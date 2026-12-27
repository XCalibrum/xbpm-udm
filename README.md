# XBPM UDM (Universal Device Manager)

An add-on for [XBPM](https://github.com/XCalibrum/abpm). It lists the devices connected to the XBPM server, lets AI
propose operations for a chosen device and exposes the approved ones to your agents as an MCP server. Messages from a
device can also start processes.

Polski opis: [README.pl.md](README.pl.md).

**Requires XBPM 0.4.4 or newer.** Triggers need XBPM with add-on forms in trigger services (newer than 0.5.4).

## Requirements

XBPM with the add-on host (Settings has an **Add-ons** tab). Devices are those of the computer that runs XBPM.

## Install

1. In XBPM open **Settings → Add-ons** and click **Install UDM**. Without Internet access download
   [xbpm-udm.zip](https://github.com/XCalibrum/xbpm-udm/releases/latest/download/xbpm-udm.zip) elsewhere and use
   **Install from a ZIP file**.
2. **MCP → UDM** appears in the menu. No restart needed.

Only a server administrator can install the add-on and manage devices. The same tab selects the model that generates
operations.

## Use

1. Open **MCP → UDM**. You see serial ports, USB devices, mice, keyboards and system printers with their online state. Network devices
   are added by address or found by scanning a local `/24` network.
2. Open a device, optionally describe it (model, firmware, what you need) and click **Generate operations**.
3. Review what would be sent to the device, select operations and save. UDM registers an MCP server for the device.
4. In a skill, add the device's MCP server. Agents with that skill get its tools. Share the skill
   the usual XBPM way to give other people access.
5. Regenerate or delete operations at any time. Before anything disappears you see the affected skills and agents.

## Robot arm and camera

Ready operations for a 4 axis arm (modelled on **ACEBOTT QD022**, checked on the simulator) and for a camera.
**Generate operations** gives them at once, without AI: review, keep them ticked and save. For other devices AI still
proposes the operations.

### Right now, without hardware

1. **MCP → UDM → Add arm simulator**.
2. **Generate operations**, then **Save selected**.
3. Switch on **Allow writing to the device**.
4. In **Camera and calibration** click **Calibrate**. For each point: **Move the arm and take a photo**, click the tip of
   the gripper (the black square), **Next**. Finally **Compute and save**.
5. Try **Move a block** with for example `{"color": "red", "x": 130, "y": -5}`.
6. For an agent: add the simulator's MCP server to a skill, with instructions such as: "Use move_object to move blocks.
   Positions are in mm: x forward from the arm base, y to the left. Check find_objects before picking, stop and report
   on any error". Then ask the agent to move the red block.

### What to prepare for the real ACEBOTT QD022

- **Nothing to flash.** UDM drives the vendor firmware (APP or Web example) over Wi-Fi.
- **Powered by 18650 cells** (according to the vendor the 5 V adapter only charges them). Charge them first.
- **Network.** The board opens its own Wi-Fi `Robot_Arm` (password `12345678`, address `192.168.4.1`). The XBPM server
  must join it and still have the Internet for the AI model, for example a cable for the Internet and Wi-Fi for the arm.
  The other way is to change the vendor sketch so the board joins your network (`WiFi.mode(WIFI_STA);
  WiFi.begin("network", "password");` instead of `WiFi.softAP(...)`) and give UDM its new address.
- **Camera** about 40 to 50 cm above the table, looking down, not moving, seeing the whole area 7 to 17 cm around the
  base. A USB camera on the XBPM server or a network (RTSP) one. Needs [ffmpeg](https://ffmpeg.org).
- **Block**: a light 2 to 3 cm cube in one strong colour (red, green, blue, yellow). A matte light or black table
  without other things in these colours, even light.

Then: **Add network** with `192.168.4.1` → **Generate operations** → **Save selected** → allow writing → choose the
camera in **Camera and calibration** → **Calibrate**.

**Be careful the first time.** The vendor firmware snaps the servos to its pose at power on. Before every motion UDM
ramps smoothly to the last pose it knows (the board does not report its own), so after using the joystick the arm
returns there first. Keep a hand at the power switch and nothing tall within reach.

### Assumptions to check after assembly

Taken from the vendor examples, editable in **Sizes and heights**:

| What | Assumed | How to check |
|---|---|---|
| shoulder axis above the table, upper arm, forearm with gripper | 80, 70, 120 mm | ruler, axis to axis |
| base servo pointing straight ahead | 98° | after **Home position** the arm faces forward |
| gripper open and closed | 170° and 100° | closed holds the block without the servo buzzing under strain |
| block, grasp and travel heights | 25, 15, 80 mm | match your block |
| shoulder and elbow ranges | 20 to 160° and 10 to 170° | constants in `acebott.py`, if something rubs |
| mechanics | serial servos, as in the vendor formulas | if heights are clearly off |

Calibration measures positions the way the arm understands them, so small horizontal length errors cancel out. Height
errors do not.

### XBPM sketch (optional)

For another 4 axis ESP32 arm, or to control it over USB with angle limits and smooth motion inside the board: install the
**esp32** boards in Arduino IDE, open `firmware/xbpm_arm/xbpm_arm.ino`, fix `config.h` (pins, lengths, ranges), upload.
In UDM open the serial port and click **Generate operations**: the board answers `id`, so you get the ready set.
Commands (115200): `id`, `config`, `state`, `move base= shoulder= elbow= [speed=]`, `grip 0..100`, `open`, `close`,
`home`, `stop`. The sketch replaces the vendor firmware and its default pins and sizes differ from QD022 (servos on
pins 5, 16, 17, 18 there).

The simulator can also run as a network device: `python python/udm_addon/sim.py --http 8080` (acts as the vendor
board), `--tcp 4520` (acts as the XBPM sketch), `--serial COM7` (virtual port).

### How it works and what it does not do

- The model never computes pixels or angles: the camera gives millimetres, UDM computes the motion. A target out of reach
  is refused before the first movement and the gripper travels sideways only at the safe height.
- Motion needs writing allowed on the arm. **Stop** always works.
- The arm cannot feel whether it holds the block. **Move a block** checks the result with the camera.
- **Take a photo** sends the picture to the AI model that asked for it. UDM stores no frames.
- Pictures reach agents with runtimes that support stdio MCP servers (e.g. Claude CLI).

## Triggers: start a process from a device

The **Triggers** section of the device page is a read-only list of what can be listened to. **Check for others** asks AI
for more reads, **Propose triggers** for ready proposals that, once added, you pick in the service.

1. In **Trigger services** add a service and choose the **Device (UDM)** kind.
2. Choose the device and what to listen to. For reads and the connection set how often to check.
3. Optionally add conditions or run **Test listening**: you see the messages and exactly what the process will receive.
4. Enter the name and the event name and save. An enabled service listens.
5. In a process choose the **Event** start with the name of the event and design how it is handled.

| Device | Sources |
|---|---|
| serial port | lines the device sends, state change |
| network | state change, TCP lines, camera motion (RTSP or HTTP without a password) |
| mouse | buttons and wheel |
| keyboard, barcode or card reader | scanned code, single key |
| USB camera | motion |
| system printer | state change |
| any | connected and disconnected |

- When listening or an operation fails, click **Ask AI what to do**. AI explains the cause and gives steps. A missing ffmpeg
  is installed from the Internet with one click on Windows (winget) and listening starts on its own. Without the Internet
  and on other systems you see what to install. UDM does not install drivers or other programs that AI points to.
- AI writes no code here either: a trigger is a source, a line pattern such as `T:{temp} H:{hum}` and conditions.
- **Only when it becomes true** raises one event when a threshold is crossed, and **Minimum interval** limits how often. One
  trigger raises at most 60 events a minute, the rest is dropped.
- Listening to keys is off until the administrator allows it for that device. Never allow it for a keyboard someone types
  on, because passwords would end up in the event log.
- Camera motion needs [ffmpeg](https://ffmpeg.org) on the XBPM server. Frames are compared in memory, not stored and not sent
  to AI.
- Mouse and keys work on Windows, when XBPM runs in a user session (not as a service), and on Linux, when the XBPM user is
  in the `input` group.
- A serial port is in use while a trigger listens to it, so operations on the same port fail until you stop the trigger.

## What can be executed

AI never writes or runs code. An operation is data for one of the built-in executors:

| Device | Operations |
|---|---|
| serial port | send a command and read the reply, read |
| network | HTTP request, TCP exchange, IPP printer state and queue |
| system printer | state, queue, print text, cancel a job |
| any | device information (USB devices offer only this) |

Safety rules:

- Operations marked **control** or **critical** are refused until the administrator enables writing for that device.
- Parameters have types and limits, and cannot add a second command or change the target host.
- Network devices must have a local (private) address. HTTP redirects are not followed.
- The permission level comes from AI. Read the command before you approve it, because a fixed serial or TCP command
  can change the device even when it is labelled as read.

Tested with automated tests, fake network devices and a real office printer on Windows (state and queue). Serial
devices, printing, and Linux and macOS have not been tried on real hardware. Triggers were tested on a fake TCP device and
a synthetic camera picture, and on Windows the listener attached to a real mouse. Real cameras, readers and serial devices
have not been tried.

The arm and camera were tested only on the simulator (including one that speaks the ACEBOTT board's HTTP protocol,
written from the vendor code) and on synthetic pictures. The XBPM sketch compiles for ESP32 but was never uploaded. No
real arm or camera has been tried.

## Development

```
npm install
npm run pack                 # web/index.js and dist/xbpm-udm.zip
python -m pytest tests/test_operations.py tests/test_triggers.py tests/test_arm.py
```

`tests/test_in_xbpm.py` runs the whole flow inside XBPM (see the file header).

License: [Apache 2.0](LICENSE).
