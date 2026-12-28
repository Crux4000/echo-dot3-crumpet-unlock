# The USB hardware mod

Getting root on `crumpet` starts with physical surgery: you open the unit and solder a **USB
data tap** onto the board. That's the whole mod — there's **no test-point short to find**.
Download mode is entered by **holding the Action button while power comes up**, which stops the
Echo's bootloader in Fastboot. There is no software-only path.

> [!CAUTION]
> Mains + mistakes. Do the soldering with the unit **unplugged**. Work data-only (see below)
> so the board still takes power from its own supply, not USB VBUS. Static-safe bench, fine
> tip, magnification. If you're not comfortable soldering to fine pads, stop here — a slipped
> iron on the wrong trace ends the project.

## Tools

- Fine-tip soldering iron, thin solder, flux
- 30 AWG enamelled / silicone wire (data lines) — kynar is ideal
- A sacrificial USB cable or a breakout, **data lines only**
- Multimeter (continuity), magnification, tweezers
- Kapton tape for strain relief
- *(photos of your board as you go — they're what makes the device report useful)*

## 1. Open the unit

> 📷 **Photo spots:** base removal, each screw, the board top and bottom once out.

<!-- STEP-BY-STEP TO CONFIRM ON THE NEW UNIT:
     - how the base/foot comes off (adhesive ring? screws under it?)
     - screw count and type
     - connectors to unplug before lifting the board (speaker, mic ring, LED ring)
     - orientation notes so it goes back together
     Fill from the teardown of this second unit with photos. -->

_(Teardown steps + photos — to document from this unit.)_

## 2. The data-only USB tap

The board is talked to over USB **data lines only** — VBUS (power) is left disconnected so the
Echo runs from its normal supply and the host just speaks USB to it. On the first unit this
was confirmed as a **data-only** tap: solder **D+** and **D−** (and **GND** for reference),
**not** the 5 V line.

| USB-A wire | Pin | Tap to | Notes |
|---|---|---|---|
| Red (VBUS) | 1 | **leave disconnected** | board self-powers; don't back-feed 5 V |
| White (D−) | 2 | **TM4** | 30 AWG, short run |
| Green (D+) | 3 | **TM5** | 30 AWG, short run |
| Black (GND) | 4 | **TM3** (TM1 is also ground) | common reference |

> 📷 **Photo spots:** the D+/D−/GND pads on the board, the wires tacked on, strain relief.

These pads worked on two `mp-prq` units here, and other owners report the same ones. Cable colours vary, so check yours
with a meter. **Go gently: the pads lift.** One on the second unit (TM45, the serial console, not needed for this) tore off
completely. Tape the wires down before you move the board.

### If USB won't show up: try a USB 2.0 hub

The Echo tries to talk high-speed USB, and thin soldered wires can't always carry it. The signs are a device that never
appears, keeps reconnecting, or drops partway through a copy. On one `pvt` unit, putting a **cheap USB 2.0 hub** between the
PC and the Echo fixed `adb` straight away. That Echo never showed up in Fastboot, and its owner can't say whether the hub helps
with that, so check your wiring first if step 1 can't find yours. Keep the wires short too, and don't use a USB 3 hub for this test.

### Why data-only

- The device boots normally on its own power, so you can enter download mode without fighting USB
  power sequencing.
- Once root + Wi-Fi ADB are set up (the post-root layer), the tap can come out entirely — on
  the first unit the "jank" USB cable was removed once ADB-over-Wi-Fi worked.

## 3. Entering download mode — the Action button (no short)

This is the part people over-complicate from generic MediaTek guides. On `crumpet` you do
**not** need to find and short a BootROM test point. The entry trigger is the **Action
button** (the one on top of the Echo) **held while power comes up**:

1. Board unplugged, USB data tap connected to the host.
2. Press and **hold the Action button**.
3. Apply power / connect while still holding.
4. Keep holding for about 10 seconds, then release.

The Echo's own bootloader stops in Fastboot and shows up on USB as `0bb4:0c01`. `crumpet-setup.py` looks for it.

> This is how it was done on the first unit: solder the USB data tap, boot holding the Action
> button, run the tool. No test-point short involved.

> 📷 **Photo spots:** the Action button, and the host recognising the device.

## 4. Reassembly (later)

Once root and ADB-over-Wi-Fi are working you can remove the tap and close the unit back up.
Keep photos of the mod in case you ever need to go back in.

> 📷 **Photo spots:** final mod before closing, unit reassembled.
