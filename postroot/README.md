# postroot/

What runs on the Echo after root. `../crumpet-setup.py` installs all of it; you don't need to do anything here by hand.

- **`root-adb-addons/`**: scripts added to the boot image.
  - `hassmic.sh` starts the satellite. It does nothing without `/data/local/hassmic/hassmic.conf`, and refuses files that
    anyone but root can change.
  - `net-keeper.sh` keeps Amazon's setup mode off and Wi-Fi up, and allows ADB (key required) from private networks only.
  - `amp-shim.sh` turns on the speaker amp on `mp-prq` boards when the kernel isn't driving it. It exits on other boards.
- **`hassmic/`**: the `crumpet` port of [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist). The GitHub Action
  builds it.
- **`scripts/`**: optional Windows diagnostics from working out the audio and Wi-Fi. None of them write to flash.

Credits are in [`../THIRD-PARTY.md`](../THIRD-PARTY.md).
