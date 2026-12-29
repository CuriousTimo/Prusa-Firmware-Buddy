# OpenPrintTag on the MINI: testing with a fake reader

The MINI has no CAN bus for Prusa's tag reader. On this branch it talks to an ESP32 with an NFC reader over the network instead. All tag logic stays in the printer.

The ESP32 firmware does not exist yet. `fake_reader.py` takes its place: it runs on a computer and answers like a reader with a spool on it. It needs Python 3.9 or newer and nothing else.

## Status

| Part | State |
|---|---|
| MINI firmware | builds, **not yet tested on a printer** |
| Network client and Prusa's request code | tested on a computer against `fake_reader.py`: detect, read, write, swap spools, reader restart |
| Screens on the MINI | not yet seen on a real display |
| ESP32 firmware, reading a real tag | to do |
| MK3.5 | E-counter only, no OpenPrintTag |

## 1. Build the firmware

    python3 utils/build.py --preset mini-en-de --bootloader yes --build-dir build-mini \
        -DDEVELOPMENT_ITEMS_ENABLED:BOOL=NO -DMDNS:BOOL=NO

The result is `build-mini/products/mini-en-de_release_boot.bbf`.

- `DEVELOPMENT_ITEMS_ENABLED=NO` is needed: the MINI has very little flash left.
- `MDNS=NO` leaves 17 KB of flash free, against 5 KB with mDNS. Without it the printer cannot be found by name, only by IP address.
- The toolchain for the WiFi module (ESP8266) does not support macOS on Apple silicon. Build on Linux there.

**Third-party displays** that flash white every 2 seconds need the patch from the `mini-lcd-fix` branch. It is not part of this branch. Apply it before building:

    git show origin/mini-lcd-fix:patch/apply.py > /tmp/apply.py
    python3 /tmp/apply.py src/guiapi/src/st7789v.cpp

## 2. Prepare the USB drive

Put these two files on it:

1. the `.bbf`
2. `prusa_printer_settings.ini`, with the IP address of the computer that runs the fake reader:

       [openprinttag]
       reader = 192.168.1.50

If the file already exists, add these lines to it. The port is always 80.

## 3. Flash the MINI

This is unsigned firmware. The MINI only accepts it after the appendix on the Buddy board has been broken off, see [Flashing custom firmware](https://help.prusa3d.com/article/flashing-custom-firmware-mini).

Press reset, then immediately press the knob twice, and choose **FLASH**.

To go back, flash an official Prusa release the same way.

## 4. Start the fake reader

    python3 fake_reader.py

The computer and the printer must be on the same network. Allow incoming connections if the firewall asks. On Linux, port 80 needs `sudo`. Open `http://<IP address>/` on another device to check that it can be reached.

Type a key and press Enter:

| Key | Action |
|---|---|
| `1` | PLA spool on the reader |
| `2` | PETG spool on the reader |
| `0` | remove the spool |
| `s` | status and consumed weight |
| `q` | quit |

The state is kept in `fake_reader.json`. Delete that file for fresh spools, then restart both the fake reader and the printer.

## 5. Test steps

Do them in this order. Each step builds on the one before.

| # | Do this | Expected on the printer | Expected in the fake reader |
|---|---|---|---|
| 1 | Settings → OpenPrintTag → Load Settings | "Settings successfully loaded" | `printer connected`, then `reader on` |
| 2 | Look at Reader Status in the same menu | Ready | |
| 3 | Go to the home screen, press `1` | "OpenPrintTag detected" with Prusament PLA Test Orange | `tag 1 detected`, then a list of `read ...` lines |
| 4 | Choose Details | the data of the spool; text and buttons fit on the display | |
| 5 | Choose Load and load filament | the spool is linked to the printer | |
| 6 | Print something small | the print runs normally | `WRITE consumed_weight` every 5 minutes and at the end of the print |
| 7 | Press `s` and compare | | the weight matches the filament used, see below |
| 8 | Press `0` | a message that the tag is gone | `tag ... lost`, `forget tag ...` |
| 9 | Press `2` | the PETG spool is detected | `tag ... detected` |
| 10 | Quit the fake reader, wait 10 s, start it again | Not detected, then Ready again | `printer connected` |
| 11 | Restart the printer | Ready without loading the settings again; the tag is found again | `printer (re)start` |
| 12 | Print with the fake reader stopped | the print is not disturbed; possibly a warning that the usage could not be written | |

**Step 7:** the PLA spool counts 1012 g for 339 m, so 1 m of filament is 2.99 g. Loading and purging count as well, so expect a bit more than the slicer says.

If something goes wrong, keep the output of the fake reader and write down what the display showed and at which step.

## 6. After this: the ESP32

The protocol is described in `src/feature/openprinttag/ip_reader.hpp`, the messages in `src/can/data_types/prusa3d/nfc`. `fake_reader.py` is a working example. What the ESP32 has to do:

- Read the fields from the tag and write them back. The printer asks for single fields, not for raw memory. Prusa's reader code in `src/module/nfc/openprinttag` does this and may be reusable.
- Use a reader chip that supports ISO 15693 (NFC-V), such as the PN5180 or ST25R39xx. The PN532 and RC522 do not.
- Report a new tag only after the printer has sent `forget_tag` for the previous one. The printer ignores it otherwise.
- Repeat an event until the printer accepts it.
- Execute a request only once when it comes in twice: the printer repeats it if the answer got lost.
- Remember that the radio was on, and the session, across its own restart. The printer does not switch the radio on again.

Known limits: the connection has no password or encryption, so use it on a trusted network only. The distance from extruder to nozzle on the MINI (320 mm, in `filament_tracker.hpp`) is a provisional value.
