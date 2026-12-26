# XBPM UDM (Universal Device Manager)

An add-on for [XBPM](https://github.com/XCalibrum/abpm). It lists the devices connected to the XBPM server, lets AI
propose operations for a chosen device and exposes the approved ones to your agents as an MCP server.

Polski opis: [README.pl.md](README.pl.md).

**Requires XBPM 0.4.4 or newer.**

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

1. Open **MCP → UDM**. You see serial ports, USB devices and system printers with their online state. Network devices
   are added by address or found by scanning a local `/24` network.
2. Open a device, optionally describe it (model, firmware, what you need) and click **Generate operations**.
3. Review what would be sent to the device, select operations and save. UDM registers an MCP server for the device.
4. Under **Skills with access** attach the device to a skill. Agents with that skill get its tools. Share the skill
   the usual XBPM way to give other people access.
5. Regenerate or delete operations at any time. Before anything disappears you see the affected skills and agents.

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
devices, printing, and Linux and macOS have not been tried on real hardware.

## Development

```
npm install
npm run pack                 # web/index.js and dist/xbpm-udm.zip
python -m pytest tests/test_operations.py
```

`tests/test_in_xbpm.py` runs the whole flow inside XBPM (see the file header).

License: [Apache 2.0](LICENSE).
