# Credits and third-party notices

This repository contains **only its author's own work** — the hardware-mod guide, the
variant / IDME detection reference, the device-report tooling, the post-root Home Assistant
layer, and the documentation — released under the MIT License (see [`LICENSE`](LICENSE)).

**The unlock is not in this repository, and neither is anyone else's unlock code.** `crumpet-setup.py` runs a separate
project that you download yourself:

- **echo-mt8167-installer** by **Devily0204**: <https://github.com/Devily0204/echo-mt8167-installer>. It does the Fastboot
  entry, RAM recovery, backup, boot chain and root-ADB work. It isn't bundled, copied or modified here; its own terms and
  NOTICE apply to it. `hooks/boot_hook.py` adds this repo's boot scripts in memory while that tool runs on your PC.
- **R0rt1z2** published the original MT8167 Echo research that this whole area grew from.

No Amazon firmware, bootloaders, binaries, signing keys, or device-identity data are included
anywhere in this repository.

## Post-root layer (`postroot/`) — dependencies it references

The `postroot/` layer (speaker shim, Wi-Fi/mic tooling, the Home Assistant voice-satellite
port) is the author's own MIT work, and it uses these third-party pieces:

- **echo-dot-assist** by **Julian Imhof** (`Gamer92000`) — MIT, Copyright (c) 2026 Julian Imhof.
  `postroot/hassmic/` follows its `devices/` layout and derives `board.c` from its `donut` board
  file; builds pin it at a fixed commit, and its LICENSE ships inside any build artifact.
  <https://github.com/Gamer92000/echo-dot-assist>
- **radar** (echo-dot-assist contributor) — origin of the stub symbol lists under
  `postroot/hassmic/devices/crumpet/stubs/` and of `hassmic.rc` / `sepolicy.rules`.
- **BusyBox** — GPLv2. The device-side add-ons call a statically linked BusyBox at runtime on the
  device; no BusyBox binary is distributed in this repository.

No Amazon firmware, binaries, keys, or device-identity data are included anywhere in this repo.
