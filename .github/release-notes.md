**Early test version. It can permanently brick your Echo**, so only use one you can afford to lose.

One `pvt` Echo has been through the whole setup with beta 1 and works in Home Assistant. No `mp-prq` Echo has done a full run yet.

**New in beta 2**, mostly from the first tester's report (thanks @dzatoah). Tested against a simulated Echo, not a real one:
- hassmic is copied over Wi-Fi when it can be, and starts again by itself if the connection drops
- a block counter instead of dozens of identical lines while it writes
- it tells you beforehand that the lights freezing is normal
- USB 2.0 hub tip for Echos that don't show up over USB

1. Get this repo: **Source code (zip)** below, and unzip it.
2. Download `hassmic-crumpet.zip` below. Leave it zipped, in Downloads.
3. Download `echo-mt8167-installer.zip` **v1.0.3** from [its own Releases page](https://github.com/Devily0204/echo-mt8167-installer/releases). Leave it zipped, in Downloads.
4. Follow the README.

Please report how it went, good or bad, with the **Test report** issue form.

`hassmic-crumpet.zip` is built from [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) (MIT, Julian Imhof). Its licence is inside.
