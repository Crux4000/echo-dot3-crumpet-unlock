**Early test version. It can permanently brick your Echo**, so only use one you can afford to lose.

Nine people have reported finishing the setup on a real Echo, on both board types, from Linux and from Windows. Two had an older
bootloader.

**New since beta 7.** Not tried on a real Echo yet:
- the boot script that keeps ADB open no longer pushes hassmic's firewall rules out of first place, which logged a harmless
  "lockdown re-applied" after each start. It's part of the boot image, so new setups get it and `--update` doesn't

**From beta 7.** Confirmed on a real Echo, installed with `--update`:
- **"Alexa" now wakes Echos on Fire OS NS6559.** That version reports the wake word in its own way, and hassmic misread it. Thanks
  @demon1977, who found the cause and proved the fix. Already set up? Run it with `--update`

**From beta 6.** Tested against a simulated Echo, not a real one. Thanks @damatter and @sylv for the reports behind these:
- **older Fire OS:** checks whether the Echo can detect whispering, and installs a hassmic build without it if not. On NS6548 the
  normal one crashed at start
- **Windows:** installs the USB library that Fastboot needs by itself
- waits for the Echo's Wi-Fi to start before showing its MAC address
- warns you, and says so in the report, if the unpacked installer has been changed
- **`--report` hides more:** Windows user names in every kind of path, and the Wi-Fi UUID. If you've already posted a report,
  check it for `uuid=` lines and your user name

**From beta 5.** Tested against a simulated Echo, not a real one:
- it asks for a name, so a second Echo doesn't get mixed up with the first (thanks @MadKezza)
- updates over Wi-Fi: run it with `--update` to put a newer hassmic on a finished Echo, with no USB. If the new version doesn't
  start, the old one is put back
- a clear message when an Echo's preloader isn't one the installer knows

**From beta 4: older bootloaders.** Tested against a simulated Echo, not a real one:
- works with echo-mt8167-installer v1.0.4 (v1.0.3 still works)
- four older bootloaders, and Echos with a different one in each slot, as one Amazon update can leave them
- the recovery is built to match your Echo's own bootloader

Older bootloaders come with older Fire OS versions. The hassmic build for those hasn't been tried on a real Echo yet.

1. Get this repo: **Source code (zip)** below, and unzip it.
2. Download `hassmic-crumpet.zip` below. Leave it zipped, in Downloads.
3. Download `echo-mt8167-installer.zip` **v1.0.4** from [its own Releases page](https://github.com/Devily0204/echo-mt8167-installer/releases). Leave it zipped, in Downloads.
4. Follow the README.

Please report how it went, good or bad, with the **Test report** issue form.

`hassmic-crumpet.zip` is built from [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) (MIT, Julian Imhof). Its licence is inside.
