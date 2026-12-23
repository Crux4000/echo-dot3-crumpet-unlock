# Echo Dot 3rd gen refresh (crumpet), Fire OS 6572: armv7, Android 7.1 bionic (API 25 on the Echo; the NDK target 24 as
# radar), Amazon mixer + Pryon.  libmixerAPI.so and libpryon.so are byte-identical to radar's (Crumpet-EarsRecon.ps1,
# 2026-12-04), so the backends and radar's stubs apply as they are.  No Wi-Fi motion module yet (crumpet's kernel 4.4.22
# arm64, as donut's: KFRAG could follow later).
TARGET  := armv7a-linux-androideabi24
AUDIO   := src/hassmic/audio_mixer.c
WAKE    := src/hassmic/wake_pryon.c
LIBS    := libmixerAPI.so libpryon.so libopus.so libz.so
