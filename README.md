# Echo Dot 3 (crumpet) to Home Assistant voice satellite

[![Support on Ko-fi](https://img.shields.io/badge/Ko--fi-Buy%20me%20a%20coffee-FF5E5B?logo=ko-fi&logoColor=white)](https://ko-fi.com/crux40000)

One guided command that turns an **Amazon Echo Dot 3rd Gen Refresh** (`crumpet`, model **C78MP8**) into a local Home
Assistant voice satellite.

**This is the glue between two other projects**, which do the heavy lifting:

- **The unlock:** [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer) by Devily0204. You download it
  separately.
- **The satellite software:** hassmic, from [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) by Gamer92000
  (Julian Imhof), built here for this model.

This repo adds the guided setup, the checks and backup around it, and the parts this model needed.

**What you end up with:** Amazon's Fire OS stays, with its microphone processing and "Alexa" wake word engine. Alexa itself is
replaced by your Home Assistant, and echo-dot-assist's firewall keeps Amazon's software on your local network. If you'd rather
replace Fire OS completely, [TECHO5](https://github.com/HuskerMinion/techo5-dot) supports this model too.

You need a soldering iron, a PC with Python 3.10+, and an Echo you're prepared to lose.

> [!WARNING]
> **This can permanently brick your Echo.** It changes the early boot stages, and most of these have no rescue mode. You use
> it at your own risk, with no warranty. Only do this to an Echo you own.

> [!IMPORTANT]
> **Status: early test version.** Thirteen people have reported finishing the setup on a real Echo, on both `pvt` and
> `mp-prq` boards, from Linux and from Windows, and most say it's running in Home Assistant
> ([reports](https://github.com/Crux4000/echo-dot3-crumpet-unlock/issues?q=is%3Aissue)). Thanks **@dzatoah**, **@thalele**,
> **@BA0707**, **@MadKezza**, **@damatter**, **@sylv**, **@demon1977**, **@pioneershahid**, **@gohamstergo**,
> **@AsteroidOrangeJuice**, **@SSSchnorcher**, **@BSRes** and **@ThaDean94**. **Two of them had
> an older bootloader**: April 2021, fully working on Fire OS NS65741 ([#4](https://github.com/Crux4000/echo-dot3-crumpet-unlock/issues/4)),
> and October 2022, where the wake word needed a fix ([#6](https://github.com/Crux4000/echo-dot3-crumpet-unlock/issues/6)).
> That fix and `--update` over Wi-Fi are now confirmed on a real Echo. The build for Fire OS without whisper detection hasn't
> been reported working on one yet.

## Testers wanted

The best tests are Echos that are easy to replace, above all ones with an older bootloader or Fire OS, or a mix of two. **Stop at step 5 if you're
unsure**: nothing before you type `WRITE` changes the Echo's software, and a report from there is
still useful. (Starting the recovery can cause small housekeeping writes to the data area, as a normal boot does.)

Afterwards, good or bad:

1. Run `python3 crumpet-setup.py --name <yours> --report`. It makes a log with your serial, Wi-Fi and addresses removed.
2. Read it through, then attach it to a **Test report** issue.

**If step 5 fails, do what it says on screen.** If that's **DO NOT UNPLUG THE ECHO**, leave the Echo and the computer on and
open the issue first. Never guess.

## How it works

The unlock is **not in this repo**. You download [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer)
yourself, and `crumpet-setup.py` checks it's a version that has been looked at here, then drives it for you:

| Step | What happens | Changes the Echo's software? |
|---|---|---|
| 1 fastboot | Finds the Echo and checks its bootloader | No |
| 2 recovery | Starts a small recovery in memory | No |
| 3 backup | Copies every partition to your PC and re-checks it | No |
| 4 plan | Dry run of everything, checks both slots | No |
| **5 install** | **Only after you type `WRITE`** | **Yes** |
| 6 boot | Normal boot, now rooted | No |
| 7 wifi | Joins your Wi-Fi | Settings only |
| 8 hassmic | Installs the satellite over Wi-Fi (or USB) and checks it's running | `/data` only |
| 9 done | Tells you what to do in Home Assistant | No |

If it stops, fix what it says and run the same command again. It picks up where it left off.

## Do it, in order

1. **Solder the USB cable.** Three wires: [docs/HARDWARE.md](docs/HARDWARE.md).
2. **Get the two downloads** and leave both zips in your Downloads folder, still zipped:
   - `echo-mt8167-installer.zip` **v1.0.4** from its [Releases page](https://github.com/Devily0204/echo-mt8167-installer/releases). Read that page too: it's a separate project with its own terms.
   - `hassmic-crumpet.zip` from [this repo's Releases page](https://github.com/Crux4000/echo-dot3-crumpet-unlock/releases).
3. **Install `adb`.** Ubuntu/Debian: `sudo apt install adb python3-venv`. Windows: Android platform-tools, on your PATH, plus
   the WinUSB driver for `0BB4:0C01` using [Zadig](https://zadig.akeo.ie). Four people have done it from Windows; Linux has had more use.
4. **Run it.**
   - Linux: `./setup.sh --name kitchen`
   - Windows: double-click `Setup-Windows.bat`. It asks for the Echo's name.
5. **Follow the prompts.** If it stops, run it the same way again and it carries on.

**Doing another Echo?** Run it again and give the new one its own name. That's how the setup tells them apart. It's only used
on your computer: Home Assistant gives each Echo a different name by itself.

## Which bootloaders work

Step 1 tells you which one your Echo has.

| Bootloader | v1.0.3 | v1.0.4 |
|---|---|---|
| `6f7225e-20230407_002912` | Yes | Yes |
| `0db8914-20221005_064411` | No | Yes |
| `24eb7bc-20220827_065252` | No | Yes |
| `8f885ae-20210414_064357` | No | Yes |
| `df24712-20210312_072713` | No | Yes |
| A different one in each slot, as one Amazon update can leave it | Only if slot A has the 2023 one | If either slot has one from this list |

- **Older bootloaders come with older Fire OS versions.** On NS6548 the unlock worked, but hassmic crashed at start: that
  Fire OS has no whisper detection ([#4](https://github.com/Crux4000/echo-dot3-crumpet-unlock/issues/4)). The setup now checks for that
  and installs a build without it. **That build hasn't been tried on a real Echo yet**, so please report how it goes.
  The same Echo works fully, wake word and replies included, since its owner put NS65741 on it by hand and kept the April 2021
  bootloader.
- **On NS6559 "Alexa" didn't wake it**, though the action button worked: that Fire OS reports the wake word in its own way
  ([#6](https://github.com/Crux4000/echo-dot3-crumpet-unlock/issues/6)). Beta 7 fixes it, confirmed on a real Echo.
  Already set up? Run it with `--update`.
- **Something else?** Please open an issue with the build number. An Amazon update may move it to one that works, but can't be
  undone.
- **Don't use `--no-button-fastboot`** to force it: an owner who did, and stopped before root, was left with no way back in.

## If something looks wrong

- **Step 4 says no slot has a supported Fire OS version:** the installer doesn't know yours yet. Nothing was written. Attach
  a `--report` to an issue at [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer/issues), which is where it
  has to be added. NS6562 and NS6564 aren't in v1.0.4 ([#5](https://github.com/Crux4000/echo-dot3-crumpet-unlock/issues/5)).
  Don't add it to the installer's files yourself: that check stops a patch being written to code nobody has looked at.
- **USB keeps dropping, or `adb` never sees the Echo:** put a plain **USB 2.0 hub** between the PC and the Echo. The soldered
  wires can't always carry high-speed USB, and a cheap hub fixed `adb` for one tester. It's worth a try if step 1 can't find the
  Echo too, but nobody has confirmed it helps there: check the wires first. See [docs/HARDWARE.md](docs/HARDWARE.md).
- **Ctrl+C does nothing in step 5:** that's on purpose, because stopping halfway could kill the Echo. The install also carries
  on if the window closes. Wait 20 minutes, then run the same command again and it tells you how it went.
- **Keep the computer awake in step 5.** The setup tries to stop it sleeping, but closing a laptop's lid can still do it.
- **The lights freeze at the end of step 5:** normal. The Echo is switching itself off. Wait for the setup to say it's done.
- **Step 8 goes over USB, not Wi-Fi:** the PC has to be on the same network as the Echo. USB still works, it's just less
  reliable.
- **Music Assistant asks for a pairing token:** it isn't printed on the Echo. A tester found it in Home Assistant: turn on
  **Sendspin pairing token** for the Echo in the ESPHome integration. They were on Home Assistant 2026.11+ and Music
  Assistant 2.10.9+.

## Updating

Three different things, and only one of them needs updating day to day:

- **The satellite software (hassmic):** goes over Wi-Fi, no USB needed.
  1. Get the newest version of this repo, and the newest `hassmic-crumpet.zip` from the
     [Releases page](https://github.com/Crux4000/echo-dot3-crumpet-unlock/releases) into Downloads, still zipped.
  2. On the computer that set the Echo up: `./setup.sh --name kitchen --update` (Windows:
     `py -3 crumpet-setup.py --name kitchen --update`). If the Echo's address has changed, add `--ip` and the new one.
  3. Your settings and the unlock stay as they are. If the new version doesn't start, the old one is put back.
- **The unlock:** needs USB, and there's normally no reason to touch it once it works.
- **Amazon's firmware:** you don't want those updates. They could undo the unlock, so keep the block below.

Don't use **Online updates** on the Echo's settings page: it hasn't been tested with this setup.

## Block it at the router

Block the Echo's MAC address from the internet, not from your own network. The setup shows you the address. Otherwise an
Amazon update could undo the work.

## Undo

- **Back to Alexa:** delete `/data/local/hassmic/hassmic.conf` over `adb shell` and restart.
- **Back to stock:** the backup in `~/crumpet-setups/<name>/` has everything, but this repo has no restore command.

That folder is **private**: it holds your Echo's serial, codes and Wi-Fi details. Never post it.

## What's here

| Path | What |
|---|---|
| `crumpet-setup.py` | The guided setup |
| `hooks/boot_hook.py` | Adds our boot scripts while the installer builds its boot image, without changing its files |
| `postroot/` | The boot scripts, the hassmic port and the diagnostic tools |
| `docs/HARDWARE.md`, `DEVICES.md` | Soldering guide and board variants |
| `tools/echo-probe` | Read-only device report with your identity removed |
| `tests/` | `python3 -m unittest discover -s tests` |

## Licence

MIT, see [LICENSE](LICENSE). Credits, and what this repo does and doesn't contain, are in [THIRD-PARTY.md](THIRD-PARTY.md).
