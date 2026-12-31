# Changelog

## 0.5.2
- The device list works like other XBPM lists: tiles or table, search, filters by status and kind, sorting, letters, pages and your own views.

## 0.5.1
- The chat on the screen (XBPM with screen assistant hooks) can use the list of devices (search) and the add and scan forms. Older XBPM works as before.

## 0.5.0
- Ready operations without AI for a robot arm and for a camera: **Generate operations** recognises the arm (ACEBOTT QD022
  with the vendor firmware over Wi-Fi, or the XBPM sketch over USB) and the camera.
- Still photo as an MCP image, finding coloured blocks in table millimetres, calibration by clicking the gripper tip,
  picking, placing and moving a block with inverse kinematics and reach checks.
- A board simulator for development and tests (`python python/udm_addon/sim.py`), not offered in XBPM.
- Optional ESP32 sketch for a 4 servo arm in `firmware/xbpm_arm`.

## 0.4.0
- A trigger is now created in XBPM's trigger services, as the Device kind next to webhook and SOAP: choose the device, what to listen to and how often to check. Test listening and conditions are optional. Requires XBPM with add-on trigger forms.
- The device page lists what can be listened to, read-only.
- The connection check has its own interval.
- "Check for others" and AI trigger proposals are in the Triggers section of the device page, without a hint field. Added proposals stay on the device and can be picked in the trigger service.
- The AI proposal of operations is inside its section and Cancel is a regular button.

## 0.3.1
- Adding a network device, scanning and trying an operation are subviews with their own address instead of dialogs, and so is editing a trigger.
- Loaders while devices are detected, a device is loading and AI is working.
- Every section of the device page can be collapsed.
- "Skills with access" is now a "Used by" related list: it only detaches. A skill gets the device in the skill editor.
- The default model option is named after the XBPM setting it uses.

## 0.3.0
- AI explains a failed listen, trigger or operation and gives steps for the server's system. Proposals may include advice about a missing driver, program or setting.
- A missing helper program (ffmpeg) is installed with one click on Windows (winget) and listening starts on its own. Without the Internet UDM says what to install.

## 0.2.0
- Device triggers: listen to a device live, let AI propose triggers from the received messages and start XBPM processes with them. Sources: serial and TCP lines, mouse buttons, barcode readers and keys, camera motion, state changes and connection. Requires XBPM with add-on events, older versions keep the previous features.
- Mice, keyboards, readers and built-in laptop cameras are on the device list.

## 0.1.1
- Model settings sit inside the add-on's collapsible section.

## 0.1.0
- First release: device discovery, AI generated operations, MCP server per device, access through skills.
