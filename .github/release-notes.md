**Early test version. It can permanently brick your Echo**, so only use one you can afford to lose.

One `pvt` Echo has been through the whole setup with beta 1 and works in Home Assistant. No `mp-prq` Echo has done a full run yet.

**New in beta 3: a safer install step. Please use this instead of beta 1 or 2.** Tested against a simulated Echo, not a real one:
- Ctrl+C or closing the window can't cut the install short any more. Before, that could have left the Echo half written
- it tries to keep the computer awake while it writes
- if the install fails, it checks that every part it wrote was put back. If it can't be certain, it says **DO NOT UNPLUG**
- needs Python 3.10 or newer, because echo-mt8167-installer doesn't start with 3.9

1. Get this repo: **Source code (zip)** below, and unzip it.
2. Download `hassmic-crumpet.zip` below. Leave it zipped, in Downloads.
3. Download `echo-mt8167-installer.zip` **v1.0.3** from [its own Releases page](https://github.com/Devily0204/echo-mt8167-installer/releases). Leave it zipped, in Downloads.
4. Follow the README.

Please report how it went, good or bad, with the **Test report** issue form.

`hassmic-crumpet.zip` is built from [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) (MIT, Julian Imhof). Its licence is inside.
