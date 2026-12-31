# Devices and board variants

`crumpet` (Echo Dot 3rd Gen Refresh, `C78MP8`) ships in more than one board variant. They
share the MediaTek **MT8167** SoC and — as far as verified — the same early boot stages, but
differ in factory layout and in some on-board parts. **Variants are allowlisted.** The
unlock refuses any board it hasn't been verified against, because a wrong early-boot write
has no recovery path on these units.

## Known variants

| Variant | Status | IDME container offset | Speaker amp (DTB node) | Notes |
|---|---|---|---|---|
| `mp-prq` | ✅ reference unit, full runs reported ([#1](https://github.com/Crux4000/echo-dot3-crumpet-unlock/issues/1), [#5](https://github.com/Crux4000/echo-dot3-crumpet-unlock/issues/5)) | `0x1C0000` | `tas5770@34` (i2c-2 `0x34`) | The unit this guide was written on |
| `pvt` | ✅ full runs reported ([#1](https://github.com/Crux4000/echo-dot3-crumpet-unlock/issues/1), [#9](https://github.com/Crux4000/echo-dot3-crumpet-unlock/issues/9)) | `0x180000` | `tas2770@44` (i2c-2 `0x44`) | Shares preloader / TEE1 / LK byte-for-byte with `mp-prq`; differs only above the unlock |
| anything else | ⛔ refused | — | — | Needs a device report before it's added |

**Why `pvt` and `mp-prq` share an unlock path:** the preloader, TEE1 and LK partitions are
byte-for-byte identical across the two, and the unlock only writes within those stages. The
differences (IDME offset, the speaker-amp node) sit *above* the unlock, so the same validated
write is expected to be safe on both. One `pvt` unit has now done the full install and works. More reports are
still welcome.

**Variant detection is by magic, not by a hardcoded offset.** The IDME identity container is
located by scanning for its `beefdeed2.1` magic rather than assuming a fixed offset, so a
unit whose factory put it somewhere new is detected rather than mis-written. The board string
(e.g. `amzn,crumpet-mp-prq`) is checked against the allowlist before any write.

## What to check on a new variant

If your unit isn't `mp-prq`, or you're not sure, run the probe and paste its output into a
[device report](.github/ISSUE_TEMPLATE/device-report.yml). The probe (see [`tools/`](tools/))
scrubs identity fields for you — but **always paste logs inside a fenced code block** so the
`[hidden]` markers aren't eaten by the renderer.

Collect (the probe does all of this):

- **Board string** — `amzn,crumpet-*` (from the unlocked device tree, or the IDME `board`
  field).
- **IDME magic offset** — where `beefdeed2.1` is found in the identity partition, and the
  partition it's in.
- **Early-boot stage hashes** — SHA-256 of `preloader`, `tee1`, `lk` (so we can tell whether
  your unit truly shares them with the verified variants — this is the safety gate for
  reusing the unlock path).
- **Partition map** — the GPT / partition table as the device reports it.
- **Chips on i2c-2** — what's actually bound (the amp is the one that differs); `ls` of the
  bound i2c drivers.

**Never paste:** your DSN, device serial, or Wi-Fi/BT MAC. The probe redacts these, but
sanity-check the output before posting anyway. These identify *your* specific unit and aren't
needed to add a variant.

## Reference-unit specifics (mp-prq)

- SoC: MediaTek **MT8167**
- IDME container: magic `beefdeed2.1` at offset `0x1C0000`
- Accepted board strings: `amzn,crumpet-pvt`, `amzn,crumpet-mp-prq`
- Shared, unlock-written stages: `preloader`, `tee1`, `lk` (identical to `pvt`)
- Differs above the unlock: speaker amp `tas5770` at i2c-2 `0x34` (vs `pvt`'s `tas2770` at
  `0x44`) — newer installers give the kernel the right details for it; `amp-shim.sh` covers the case where they don't.
