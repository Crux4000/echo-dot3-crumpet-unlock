# hassmic on crumpet

Port of [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist)'s `hassmic` (Home Assistant voice
satellite that keeps Amazon's audio front end and wake word engine and replaces only the Alexa client) to the Echo Dot
3rd gen refresh, `crumpet` (C78MP8), which echo-dot-assist does not support.

- `devices/crumpet/` is a model directory in echo-dot-assist's layout (`devices/README.md` there). The workflow
  `.github/workflows/hassmic-crumpet.yml` copies it into echo-dot-assist pinned at `17b6380` and builds with the NDK,
  linking against radar's stub libraries: crumpet's `libmixerAPI.so` and `libpryon.so` are byte-identical to radar's.
- `patches/` are changes to echo-dot-assist itself, applied by the same workflow. `0001`: Fire OS NS6559's `libpryon.so` lays
  out its wake word result differently, so "Alexa" was never noticed there (found by @demon1977, #6).
- `board.c` takes donut's values (every path checked on crumpet with `Crumpet-EarsRecon.ps1`). Not set yet: speaker
  gain (the amp is at i2c 2-0x34, see `the README`), calls, music latency, the volume curve.
- Proven before the port (`Crumpet-EarsTest.ps1`, 2026-12-04): `micAsr` from the mixer as the puffin user, and Amazon's
  Pryon accepted 3 of 3 spoken "Alexa"s on it.

echo-dot-assist is MIT licensed (Copyright (c) 2026 Julian Imhof); `board.c` here is derived from its donut file and
the stub symbol lists, `hassmic.rc` and `sepolicy.rules` are radar's. The build artifact carries its LICENSE.
