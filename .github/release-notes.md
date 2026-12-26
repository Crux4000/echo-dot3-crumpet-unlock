**Early test version. It can permanently brick your Echo**, so only use one you can afford to lose.

Four people have reported finishing the setup on a real Echo, on both board types, from Linux and from Windows.

**New in beta 5.** Tested against a simulated Echo, not a real one:
- it asks for a name, so a second Echo doesn't get mixed up with the first (thanks @MadKezza)
- updates over Wi-Fi: run it with `--update` to put a newer hassmic on a finished Echo, with no USB. If the new version doesn't
  start, the old one is put back
- a clear message when an Echo's preloader isn't one the installer knows

**From beta 4: older bootloaders.** Tested against a simulated Echo, not a real one:
- works with echo-mt8167-installer v1.0.4 (v1.0.3 still works)
- four older bootloaders, and Echos with a different one in each slot, as one Amazon update can leave them
- the recovery is built to match your Echo's own bootloader

Older bootloaders come with older Fire OS versions, and this hassmic build hasn't been tried on those yet.

1. Get this repo: **Source code (zip)** below, and unzip it.
2. Download `hassmic-crumpet.zip` below. Leave it zipped, in Downloads.
3. Download `echo-mt8167-installer.zip` **v1.0.4** from [its own Releases page](https://github.com/Devily0204/echo-mt8167-installer/releases). Leave it zipped, in Downloads.
4. Follow the README.

Please report how it went, good or bad, with the **Test report** issue form.

`hassmic-crumpet.zip` is built from [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) (MIT, Julian Imhof). Its licence is inside.
