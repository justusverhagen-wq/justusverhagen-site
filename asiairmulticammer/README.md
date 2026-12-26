# ASIAirMulticammer: extra cameras that follow the ASIAir

By Justus Verhagen (with Claude Opus 5.5) · [justusverhagen.com](https://justusverhagen.com)

ASIAirMulticammer lets you image with **two or more main cameras on one mount**
while a ZWO ASIAir runs the night. A Raspberry Pi drives the extra ZWO cameras
(ASI533MC Pro, ASI2600MC Pro, any ZWO). It listens to the ASIAir's guider, starts
a sub on each camera only when that sub can finish before the ASIAir's next
dither, and drops any sub that a dither interrupts anyway. Each camera has its own
exposure, gain, offset and cooling, and can have its own focuser (with autofocus),
filter wheel and rotator. A photo camera such as a Fujifilm X-T5 can be fired in
step too. You control it all from one web page on your Mac, iPad or phone.

> **Not made by or affiliated with ZWO.** ASIAir and ASI are ZWO's trademarks,
> used here only to say what this works with. It only *listens* to the ASIAir's
> guider and never changes the ASIAir. Use at your own risk.

**Download:** [asiairmulticammer.zip](asiairmulticammer.zip) (the folder you copy
to the Pi). Source code: [GitHub](https://github.com/justusverhagen-wq/justusverhagen-site/tree/main/asiairmulticammer).

### Why this exists

- The **ASIAir app drives only one imaging camera** (plus the guide camera).
  Rooting the ASIAir doesn't change that: the limit is in ZWO's app.
- **Two ASIAirs on one mount** work, but they can't talk to each other: when one
  dithers, the other's sub is trailed and wasted.
- **NINA or INDI on a mini PC** can run several cameras with synchronised dithers,
  but then you leave the ASIAir app behind.

ASIAirMulticammer keeps the ASIAir in charge (plate solving, guiding, dithering,
meridian flips, its own camera) and makes the extra cameras follow it.

### Quick start

1. Get a Raspberry Pi 5 with a 5 A power supply (section 1).
2. Write Raspberry Pi OS Lite to a card with the hostname `multicammer` (section 2).
3. Copy the `multicammer` folder to the Pi and run `bash install.sh` (section 3).
4. Open **http://multicammer.local:8080**, pick your ASIAir, press **Start**, then
   start your ASIAir plan as usual (section 4).

Several cameras, including identical ones: see section 11.

---

## 1. Parts

| Part | Notes |
|---|---|
| Raspberry Pi 5, 4 GB | 8 GB is fine too; more memory isn't needed |
| Official Raspberry Pi active cooler | the Pi 5 gets hot without it |
| Case that fits the cooler | e.g. the official Pi 5 case |
| microSD card, 64 GB, A2 rated | e.g. SanDisk Extreme. Holds the system and about a week of nights |
| Power: 5 V / 5 A USB-C | indoors: the official 27 W Pi 5 supply. At the scope: a 12 V to USB-C 5 V/5 A converter on your 12 V supply |
| USB 3 cable, camera to Pi | plug into one of the Pi's **blue** USB ports |

Why 5 A: the camera's 12 V input only runs the cooler. Its electronics still draw
power over USB, and the Pi 5 only allows enough USB current with a full 5 A supply.

Storage: an ASI2600MC Pro frame is about 52 MB. At 250 s subs that's about
6 GB a night. The ASI533MC Pro is about a third of that.

---

## 2. Prepare the SD card (on your Mac)

1. Install **Raspberry Pi Imager** from raspberrypi.com/software.
2. Choose device **Raspberry Pi 5**, OS **Raspberry Pi OS Lite (64-bit)**
   (under "Raspberry Pi OS (other)"), and your SD card.
3. When it offers **OS customisation**, choose **Edit settings**:
   - Hostname: `multicammer`
   - Username and password: pick your own (the examples below use `astro`)
   - Wireless LAN: your WiFi name and password, and your country
   - Locale: your time zone
   - Services tab: **Enable SSH**, "use password authentication"
4. Write the card, put it in the Pi, connect power. Give it 2-3 minutes on first boot.

Tip: in your router's app or settings, reserve fixed addresses for the ASIAir and for
`multicammer`, so the ASIAir's address (e.g. 192.168.1.50) never changes.

---

## 3. Install ASIAirMulticammer (from your Mac's Terminal)

Download [asiairmulticammer.zip](asiairmulticammer.zip) and double-click it in your Downloads
folder, which gives a `multicammer` folder. Then, with your own user name in place of
`astro`:

```
ping -c 3 multicammer.local
scp -r ~/Downloads/multicammer astro@multicammer.local:~/
ssh astro@multicammer.local
```

Now you're typing on the Pi:

```
cd multicammer
bash install.sh
sudo reboot
```

The installer takes a few minutes. It installs ZWO's camera driver, sets Multicammer
to start automatically at power-on, and shares the images folder with your Mac.
The reboot is needed once, for a USB memory setting that big frames need.

---

## 4. Use it

**Control page:** open **http://multicammer.local:8080** on your Mac or iPad
(same WiFi as the Pi). Add it to your iPad home screen for one-tap access.

**Each night:**
1. Power the ASIAir, the cameras' 12 V and the Pi.
2. Open the control page. In the **ASIAir** card, pick which ASIAir this Pi follows
   (e.g. RASA). Check the two pills: that ASIAir connected, and all cameras found
   (e.g. "cameras: 2 of 2").
3. Optional: press **Cool now** while you set up, so the sensors are cold by the
   time the first frame starts.
4. Set the **Object** name, then press **Start**.
5. Start your ASIAir sequence as usual. The Pi follows it on its own, and stops by
   itself when the ASIAir's plan has ended (below).

**Cooling follows the night.** The coolers only run after **Start** or **Cool now**.
**Stop** switches them off and lets the sensors warm up slowly. Leaving the cameras
plugged in during the day no longer keeps them cooling.

**End of night, automatic.** Once the ASIAir has guided since you pressed Start,
Multicammer watches for it to stop guiding for good. If it goes **30 minutes without
guiding**, or is switched off, Multicammer takes the night as over: it stops imaging and
switches the coolers off, just like the ASIAir's own "Turn Off Cooling" at the end of
a plan. Your mid-night pauses (meridian flip waits of 11–15 min, re-centring,
autofocus) are well under 30 minutes, so they don't end the night. The Guider card's
**End of night** row shows the count. Change the 30 in the shared settings (0 = never
stop by itself). It never ends a night in which the ASIAir hasn't guided yet, so a
slow start at dusk is safe.

**Anti-dew heater.** Cameras that have one (the ASI2600MC Pro does; the card says
"not on this camera" otherwise) get a tick-box, on by default. When ticked, the heater
stays on all the time, including after Stop and after the end of the night, until
the camera loses 12 V.

**Your ASIAirs.** The ASIAir card keeps a list of your ASIAirs with nicknames
(Askar, RASA, ...). Pick the one to follow from the dropdown. **Search the network**
lists every ASIAir that's switched on, with **Add** buttons to name new ones.
Multicammer learns each one's hardware (MAC) address the first time it connects. If the
router later gives it a new IP, Multicammer notices that it can't connect, searches the
network (a few seconds) and finds it at its new address by itself, which the log
reports. It also notices if a *different* ASIAir now answers at the old address,
and won't follow the wrong one. Reserving the addresses in your router (in the TP-Link Deco app: More >
Advanced > Address Reservation) is still a good idea.

The page shows the guider and dither timing, then a card per camera: what it's
waiting for (cooling, settle wait, window open, next dither), its temperature and
cooler power, a preview of its last frame and its settings. A log is at the bottom.

If the Pi loses power mid-night, it comes back up and resumes on its own: the
Start/Stop state is remembered.

**Test shot:** each camera card has a **Take test shot** button with its own exposure
(2 s by default). It takes one frame straight away, whatever the ASIAir is doing and
whether or not you've pressed Start, with that card's gain and offset. It's saved in a
`test` subfolder of that camera's folder (`date/object/label/test/`), named `..._Test_...`
and marked `IMAGETYP = Test`, so you can check folders, file names, headers and the
preview without test frames ending up among your lights. Stop cancels a running one.

**Get your images:** in Finder, Go > Connect to Server, enter
`smb://multicammer.local/multicammer`, choose Guest. Frames are in
`date/object/camera-label/` folders as FITS, with exposure, gain, offset,
temperature, Bayer pattern (RGGB), camera label and serial number in the headers,
ready for stacking.

**Names and times.** File names carry the **Pi's local time** at the start of the
sub, e.g. `M31_rasa_Light_L_300s_g100_-10C_20261216-224013.fits`. The FITS header
keeps the UTC time (DATE-OBS), which stacking programs expect. The **date folder is
the night's date**: everything from noon to noon the next day goes in the evening's
folder, so a night doesn't split at midnight. The Guider card shows the **Pi clock**.
If its time zone is wrong, set it once on the Pi:

```
sudo timedatectl set-timezone America/New_York
```

**Histogram.** Under each preview: the last frame's histogram (red, green and blue
for a colour camera; log scale), with the median, mean and maximum, and how much is
saturated. **Zoom** shows the range that holds the sky and the fainter stars. The
sky peak should sit clear of the left edge (raise the offset if it touches 0).

---

## 5. Settings that matter

Shared settings (one set for all cameras):

| Setting | What to put |
|---|---|
| Object | the target; used in folder and file names |
| Night is over after no guiding for | 30 min (see "End of night" above); 0 = never stop by itself |
| ASIAir exposure | your ASIAir light exposure, e.g. 300 |
| ASIAir dithers every N frames | as set in the ASIAir (e.g. every frame: 1) |
| Settle wait | how long to wait after a dither when only lock jumps are known (45 s covers your logged settles) |

Each camera's own settings, on its card. Change any of them, then press **Update camera**
(the button lights up when there's something to update). It takes effect at once, also
mid-night; if a sub is running, from the end of that sub (a sub is never changed halfway).

| Setting | What to put |
|---|---|
| Label | a short name like `left` or `533`: used for its folder and file names |
| Which camera | filled in for you with the camera's serial (section 11) |
| Exposure | this camera's sub. The card tells you how many fit per dither window |
| Gain, Offset | as for your darks |
| Cooler target | the sensor temperature for your darks. The first sub waits until the sensor is within 1 °C of it (up to 15 min) |
| Use the cooler | untick for an uncooled camera or a warm-weather test. Ticked, it runs only after Start or Cool now |
| Anti-dew heater | on by default; stays on all the time when ticked |
| Use this camera | untick to pause one camera while the others keep going |

**Cooling takes a few minutes.** ZWO's cooler ramps its power up gradually (on the
ASI533MC Pro: 0 to 6% and 15.2 to 14.6 °C in the first 30 s), so going from room
temperature to −10 °C takes several minutes. Multicammer holds the first sub until
the sensor is within 1 °C of the target, so early frames still match your darks.
If the target can't be reached on a warm night, it starts anyway after 15 minutes
and the page says so. Change the target mid-night and it waits again. In
`config.json`: `wait_for_cooling`, `cooling_tolerance_c`, `cooling_timeout_min`.

How long a sub can be with a 300 s ASIAir exposure:
- **Lock-only mode** (before ZWO's settle events are known): about **250 s**.
- **Event mode** (after the clear-night capture): about **290 s**.

A camera's exposure doesn't have to match the ASIAir's: several shorter subs per
window work too (e.g. 2 x 120 s), and each camera can use a different length.

---

## 6. How it decides (safety rules)

- **Starts a sub** only while the ASIAir is guiding, after the master has
  resumed from a dither, and only if the sub will end before the next dither.
- **Aborts and drops a sub** if a dither happens during it, or if the ASIAir
  stops guiding on purpose (re-centre, meridian flip, autofocus, end of night),
  because the mount may move.
- **Keeps exposing** if the guide star is lost and the ASIAir re-selects one:
  the ASIAir keeps exposing too, and the mount isn't slewing.
- Learns ZWO's settle events by itself: the first time it sees the master resume
  with a settle event, it switches from lock-only timing to event timing.

These rules come from logged ASIAir sessions: dithers moved the guide lock
0.6-6.8 px, a new guide star moves it hundreds of px, and successful settles took
10-50 s.

---

## 7. The ASIAir's settle events

Multicammer works out ZWO's settle events by itself: the first time it sees the
master resume with a settle event (`SettleDone` by default), it switches from
lock-only timing to the tighter event timing, and the log says so. If your ASIAir
uses other names (the live helper in section 10B shows them), put them in two lines
of `~/multicammer/config.json` on the Pi, `dither_begin_events` and
`resume_events`, then:

```
sudo systemctl restart multicammer
```

---

## 8. Updating and troubleshooting

**Install a new version:** copy the new `multicammer.py` over the old one, then
`sudo systemctl restart multicammer`.

**Watch the log live:** `ssh astro@multicammer.local`, then `journalctl -u multicammer -f`.

| Problem | Check |
|---|---|
| Page won't open | Pi powered and on the same WiFi? Try `ping multicammer.local` |
| "camera: not found" | USB cable in a blue port; on the Pi run `lsusb \| grep 03c3` (ZWO devices show up) |
| "camera with serial … not connected" | that camera is unplugged, or another camera slot has it (see Connected cameras) |
| A camera on the wrong scope | swap the two cards' "Which camera" serials (section 11) |
| "ASIAir: not connected" | ASIAir switched on and on the same network? Press **Search the network** in the ASIAir card: it shows where it is now. A brand-new entry has no hardware address yet, so Multicammer can only find it by itself after one successful connection |
| Waits forever for "first dither" | Normal right after Start: it learns the master's timing from the first dither |
| Every sub aborted | Exposure too long for the window: lower it to what the page suggests |

**Try it without a camera** (any Mac or Pi): `python3 multicammer.py --simulate-camera 2`
(two identical simulated cameras).

**List the connected cameras and their serials:** stop the service
(`sudo systemctl stop multicammer`), then `venv/bin/python multicammer.py --list-cameras`,
then `sudo systemctl start multicammer`.

---

## 9. Test the camera on your Mac first (no Pi needed)

This runs Multicammer's own camera code against your real ASI533MC Pro or
ASI2600MC Pro: connect, gain/offset, temperature, a 2 s exposure, an aborted
exposure, and saving a FITS plus preview. Plug the camera into the Mac by USB and
close any other ZWO software (ASIStudio) so it doesn't hold the camera.

You need **Homebrew** (check with `brew --version`; if it's missing, install it
from brew.sh). ZWO's Mac driver relies on a USB library, libusb, that Homebrew
provides.

**One-time setup**, in Terminal:

```
cd ~/Downloads/multicammer
curl -fsSL https://raw.githubusercontent.com/indilib/indi-3rdparty/master/libasi/mac_arm64/libASICamera2.bin -o libASICamera2.dylib
python3 -m venv venv-mac
venv-mac/bin/pip install zwoasi numpy astropy pillow
brew install libusb
install_name_tool -add_rpath "$(brew --prefix libusb)/lib" libASICamera2.dylib
codesign --force -s - libASICamera2.dylib
```

What these do:
- `curl` downloads ZWO's camera driver for Apple Silicon Macs (on an Intel Mac,
  use `mac_x64` instead of `mac_arm64`).
- `python3 -m venv` and `pip install` make a private Python environment with the
  libraries the test needs. If macOS offers to install developer tools when you
  type `python3`, click Install and run the line again.
- `brew install libusb` installs the USB library the driver needs.
- `install_name_tool` tells the driver where Homebrew keeps libusb. Without it
  you get `Library not loaded: @rpath/libusb-1.0.0.dylib`.
- `codesign` re-signs the driver: Apple Silicon won't load a library that was
  changed without a fresh signature. The warning about an invalid signature
  from the previous line is expected; this fixes it.

**Run the test** (camera on USB, ASIStudio closed):

```
venv-mac/bin/python camera_test.py
```

Each step prints PASS or FAIL, and you can open `camera_test.jpg` to see the
frame. It starts by listing every connected camera with its serial number; with
more than one camera plugged in, add `--index 1` to test the second one. Expect the 2 s exposure to take about 2.6 s: the extra is the download
over USB.

**Test the cooler too** (camera's 12 V connected):

```
venv-mac/bin/python camera_test.py --cool
```

It switches the cooler on with a target 5 °C below the current reading, watches
for a minute and checks that the sensor cools.

**Tested** on 2026-12-13 with an ASI533MC Pro on an Apple Silicon Mac: connect,
gain/offset, exposure, abort and saving all passed, and the cooler drew power and
cooled the sensor. Two things it showed:
- Right after connecting, the camera reports the sensor at exactly 0.0 °C, until
  it has measured. Both the test and Multicammer treat that first 0.0 as "not
  measured yet"; later readings are real.
- The cooler ramps slowly (see section 5), so the cooler test only checks that
  the cooler draws power and the sensor cools by at least 0.5 °C in a minute.
  If the sensor was already cold (Multicammer was cooling it) it first warms up
  towards the new target; the test also passes once it turns round and falls.

On the Pi, the same test is
`venv/bin/python camera_test.py --lib /usr/local/lib/libASICamera2.so`
(no Homebrew steps needed there: the installer handles libusb).

---

## 10. Testing without the sky

### A. Simulated ASIAir + your real camera, on the Mac (no Pi, no ASIAir)

`asiair_sim.py` pretends to be the ASIAir's guider. It speaks the same language
on port 4400 (including hanging up after 15 s of silence) and plays a night
compressed into minutes: 30 s master exposures, a dither after each, settles of
5-15 s, a lost guide star every 4th exposure and a deliberate stop to "re-centre"
every 6th. Multicammer follows it with your real camera.

Setup: do the one-time setup from section 9 in this folder (driver, Python
environment, libusb), with the camera on USB and its 12 V connected.

Terminal window 1, the simulator:
```
cd ~/Downloads/multicammer
venv-mac/bin/python asiair_sim.py
```

Terminal window 2 (Cmd+N), Multicammer with the test settings:
```
cd ~/Downloads/multicammer
venv-mac/bin/python multicammer.py --config test_config.json
```

Open **http://localhost:8080** in a browser and watch it work. `test_config.json`
keeps your real settings untouched; it uses 12 s subs, a cooler target of 10 °C
(stops waiting after 3 minutes) and saves frames to `test_images`.

What you should see:
- the page waits for the cooler, then for the first dither
- each sub starts after the simulator's "SettleDone" and ends before its next DITHER
- through "GUIDE STAR LOST" it keeps exposing
- at "STOP GUIDING ON PURPOSE" no sub is running (or the running one is aborted)

To test lock-only mode, stop both (Ctrl+C) and start the simulator with
`--no-events`, then Multicammer again. Each time Multicammer starts it forgets which
mode it learned. Press **Stop** on the page afterwards to switch the cooler off.

Add `--end-after 3` to the simulator to rehearse the end of the night: after three
exposures it stops guiding for good. Set "Night is over after" to 0.5 min for the
test, and Multicammer stops and switches the cooler off about half a minute later.

### B. Your real ASIAir, guiding on a star on a monitor (finds ZWO's event names)

This replaces the clear-night capture. You need: the mount connected to the
ASIAir, the guide camera with a guide scope (or a camera lens) that can focus
at room distance, and a monitor or laptop 5-10 m away in a dark room.

1. Open **artificial_star.html** (in this folder, or online at justusverhagen.com/asiairmulticammer/artificial_star.html) on the
   monitor. Press **F** for full screen and **H** to hide the controls.
2. Aim the guide camera at the star and focus it in the ASIAir's guide view.
   A 120 mm guide scope needs about 2.5 mm more focuser travel at 6 m than for
   the sky; longer guide scopes need more distance or a camera lens. Lower the
   brightness if the star saturates.
3. **Turn tracking off** in the ASIAir's mount settings. A tracking mount sweeps
   the guide camera off a fixed dot at about 15"/s, faster than guiding can
   correct. With tracking off, the guide pulses move the mount around the dot,
   so calibration, guiding and dithers work normally.
4. Calibrate and start guiding from the guide page.
5. On the Mac (same WiFi as the ASIAir): `python3 asiair_live.py` and open the
   page it shows.
6. Make the ASIAir dither. Try the button first:
   - **Dither now** on the live page (amount in guide pixels, default 3). Click
     once to arm it, again to send. It asks the guider to dither the way NINA
     does, so no main camera, Autorun or plate solving is involved. The helper's
     own lines show the guider's answer. If it says the command isn't known,
     ZWO doesn't support it: use the Autorun instead.
   - **Autorun** (not a Plan, since Plans re-centre and plate solve regardless):
     main camera covered, 10-20 s exposures, dither every frame, auto-focus,
     auto-centre and meridian flip off. Autorun doesn't start guiding by itself,
     so have guiding running first.
7. After 3-4 dithers press **Copy summary** on the live page. It lists ZWO's real
   names for "dither started" and "master resumed", which go into `config.json`
   if they differ from the defaults (section 7).

If the ASIAir switches tracking back on when the Autorun starts, the star will
slide out of the guide box. Then use the star page's **drift**: set the speed to
the "full sidereal drift" value it shows (or a bit less), and turn the direction
until the star stays put in the guide view. Guiding corrects the remainder.

Optional: run Multicammer against the real ASIAir at the same time. Copy
`test_config.json` to `real_test.json`, set `asiair_ip` to your ASIAir's address
(see your router's app) and `master_exposure_s` to the Autorun exposure, then
`venv-mac/bin/python multicammer.py --config real_test.json`.

---

## 11. Several cameras on one Pi

Multicammer drives every camera from one program: one connection to the ASIAir, one
dither timing, a card per camera on the page, and a folder per camera.

**Adding a camera:** plug it in (USB into the Pi's other **blue** port, 12 V to the
camera), then on the page press **Add a camera slot**. A new card appears; give it
a label, exposure, gain, offset and cooler target, and press **Update camera**.

**Removing a camera:** press **Remove** at the top right of its card. Its settings are
deleted; if a camera is connected to that slot, Multicammer stops any sub, switches its
cooler off and lets it go. The last card can't be removed: untick **Use this camera**
to pause it instead. A card with an empty "Which camera" takes any free camera, so
remove spare cards you don't need.

**How Multicammer tells cameras apart.** Every ZWO USB 3 camera has a serial number
built in (16 characters, e.g. `1a2b3c4d5e6f7a8b`). The **Connected cameras** table
on the page lists each camera's model and serial, and which card uses it. A card's
**Which camera** field can hold:

- nothing: the card takes the first free camera,
- a model, e.g. `2600`: the first free camera with that in its name,
- a serial: exactly that camera.

The first time a card gets a camera, Multicammer saves that camera's serial into the
card's **Which camera**. From then on each card always gets the same physical
camera, whichever USB port it's in and whatever order the Pi finds the cameras in
after a reboot.

**Two identical cameras** (e.g. two ASI2600MC Pro) report the same model, so only
the serial tells them apart. Set them up like this, once:

1. Plug in only the camera on the first scope. Add or use a card for it, label it
   (e.g. `left`) and let it connect: its serial is saved into the card.
2. Plug in the second camera, press **Add a camera slot**, label it (`right`).
   It takes the only free camera and saves that serial.

If both were plugged in from the start, Multicammer still gives each card a different
camera and saves the serials, but it can't know which scope is which; the card
shows a note saying so. Take a quick look at the previews (or cover one scope),
and if they're the wrong way round, swap them: copy each serial from the
Connected cameras table (click a serial to copy it) into the other card's
**Which camera**, and save both cards. Each card lets go of its camera and picks
up the other one within about 10 seconds.

**Power.** Each camera's electronics run from the Pi's USB even with 12 V on the
camera (12 V only runs the cooler). With the official 5 A supply the Pi gives USB
devices 1.6 A in total, which should cover two cameras. If the Pi warns about USB
power, or a camera drops out under load, use a **powered USB 3 hub**.

**Mounting.** Only the ASIAir's guide scope is guided: the extra scopes must be
rigidly fixed to the main one, or slow flex between them shows up as drift in
their frames. Check the mount's payload with everything on it.

Tested in simulation with two identical cameras taking 12 s and 5 s subs: each got
its own camera, both fitted their subs between the same dithers, the cards kept
their cameras when the Pi found them in the opposite order, and swapping serials
on the page swapped the cameras.

---

## 12. Focusers, autofocus, filter wheels and rotators

Each astro-camera card has three fold-out sections under its settings: **Focuser and
autofocus**, **Filter wheel** and **Rotator**. Pick the device from the list, press
**Update camera**, and its status appears on the card.

**Which devices.** ZWO's own EAF focuser, EFW filter wheels (5, 7 and 8 position)
and CAA rotator run through ZWO's drivers, like the cameras. With two of the same,
the card pins itself to the serial number of the one it gets, just as cameras do.
Other brands run through **INDI**, the open driver system KStars/Ekos uses on Linux.
install.sh installs it, and the list then offers about 45 focusers (Pegasus, PrimaLuce
Esatto/Sesto Senso, MoonLite, Deep Sky Dad, Baader SteelDrive, the open-source
myFocuserPro2, and more), filter wheels (QHY, Xagyl, Optec, Quantum and others)
and rotators (Pegasus Falcon, Pyxis and others). For a device on a serial port,
pick its port from the list (the `/dev/serial/by-id/...` names stay the same
whichever USB socket you use). NINA's ASCOM drivers are Windows-only. A device that
only has an ASCOM driver won't work on the Pi.

First test, for the ZWO ones (stop Multicammer so it isn't using them):

```
sudo systemctl stop multicammer
cd multicammer
venv/bin/python accessory_test.py
sudo systemctl start multicammer
```

It lists each EAF / EFW / CAA with its serial, reads the EAF's position and
temperature, moves it out 200 steps and back, and turns the wheel to slot 2 and back.

**Focuser position.** The card counts the focuser's position from your own zero:
**Set zero here** calls the current position 0 (the focuser doesn't move), and
**Go to** moves to a position on that count, e.g. `0` to come back, `-200` to go 200
steps in. The focuser's own step count stays alongside (the EAF keeps it itself, 0 to
its maximum, so there's room on both sides for autofocus). Light frames carry both
in their headers: FOCUSPOS (the focuser's count) and FOCUSREL (from your zero).

**Autofocus.** **Run autofocus now** works at any time. It's done between subs, never
during one. Multicammer steps the focuser through a row of positions centred on where
it is now (**Points**, **Step between points**), takes a short frame at each, measures
the stars' half-flux radius (HFR), and fits the V-curve to find the best position,
also between the points it sampled. If the best focus turns out to be beyond one end
of the row, it adds points that way. The card shows the curve and the result. If it
fails (clouds, too few stars, no clear V), the focuser goes back where it started.

It works in two passes: a coarse row, then a fine row (steps a third as big) around
the best of the coarse one. A pass uses the V-curve fit when the curve is clean, and
otherwise the lowest point it measured, so a noisy curve still gets close instead of
giving up. A check frame at the end confirms the stars really are smaller there. On
the chart, blue dots are the coarse pass and yellow the fine one.

**In wind or bad seeing**, the star sizes jump from frame to frame. Longer frames
(5–10 s) average that out, and **Frames per point** = 2 or 3 takes the median of
several frames at each point (it takes 2–3 times longer).

Setting it up: on the first clear night, press **Run autofocus now** and look at the
curve. A good row has the ends 3–5 times the HFR of the middle. If the V is too
shallow, increase the step; if the ends are huge blobs, reduce it. **Backlash
compensation** makes every move finish moving outward. Use it if your focuser has
slack, or set the backlash in the EAF itself and leave this at 0.

With **Autofocus by itself** ticked, it refocuses while imaging:

- **at Start**,
- **after the meridian flip**: when guiding comes back after a pause of at least
  8 minutes (shared setting; your flip waits were 11–15 minutes, while re-centring
  and the ASIAir's own autofocus are shorter),
- **after a temperature change** of 1.5 °C (adjustable) since the last focus, read
  from the focuser's temperature probe (the EAF has one; the camera's sensor
  temperature is useless for this because it's cooled).

An automatic run waits until the ASIAir is guiding. If the ASIAir stops guiding
during the run (the mount may move), the run stops, the focuser goes back, and the
run tries again once guiding is back. A dither during an autofocus frame just
repeats that frame. Each light frame records the focuser position and temperature
in its header (FOCUSPOS, FOCTEMP).

**Filter wheel.** Set the **filter names** in slot order (ZWO wheels don't store
them; INDI wheels supply their own). **Filter plan** cycles filters: `L:4, R:2, G:2,
B:2` takes four L subs, then two each of R, G and B, and repeats. Only completed subs
count, so a sub cut short by a dither is taken again with the same filter. The wheel
turns right after a sub, and the plan starts over at each Start. Leave the plan empty
to stay on the current filter (choose one with **Move to this filter**).

Each filter gets its own folder (`date/object/camera/R/`) and its name in the file
name and the FILTER header, as stacking programs expect. **Focus offsets** shift the
focuser for each filter relative to the autofocus filter: `R:15, G:10, B:25` moves 15
steps out for R. Autofocus always runs with the **autofocus filter** (default: the
first in the plan), and the offsets apply from there.

**Rotator.** Enter the **angle** and press Update camera. It turns there between subs
and holds the next sub until it's done. Leave it empty to leave the rotator alone.

---

## 13. Photo cameras (Fujifilm, Canon, Nikon...)

A photo camera on its own tripod or a second mount can be fired in step with the
dithers too. It isn't connected to the Pi by USB. Only its wired-remote socket is,
through a small isolating circuit. **Add a photo camera** adds a card for it: set the
camera to **Bulb**, and Multicammer holds the shutter open for the card's exposure
inside each dither window, exactly as for the astro cameras. If a dither comes
during a frame, it lets go of the shutter early. The camera then saves a short frame,
which frames.csv marks as cut short so you can delete it.

**It's not a 5 V signal.** A camera's remote socket isn't driven with a voltage.
The camera itself holds its shutter and focus contacts at about 2–3 V, and a remote
release just **connects them to the camera's ground**. So the Pi must never be wired
to the socket directly: it switches the contacts through **optocouplers** (an LED and
a light-sensitive transistor in one chip), so the camera and the Pi aren't electrically
connected at all.

**Parts** (a few dollars):
- a 2-channel optocoupler board with PC817 chips (sold for Arduino/Raspberry Pi), or
  two PC817 / 4N25 chips with two 330 Ω resistors,
- a remote-release cable for your camera that you can cut open. For the **Fujifilm X-T5**:
  any 2.5 mm stereo (3-contact) plug cable, as used by Fuji's RR-100,
- 3 jumper wires to the Pi's pins.

**Wiring** (Pi pin numbers are the physical pins on the 40-pin header):

```
Pi pin 11 (GPIO 17) --330 Ω--> optocoupler 1 LED (+) ; LED (-) --> Pi pin 9 (GND)
Pi pin 13 (GPIO 27) --330 Ω--> optocoupler 2 LED (+) ; LED (-) --> Pi pin 14 (GND)

optocoupler 1 transistor: collector --> SHUTTER wire,  emitter --> camera GROUND wire
optocoupler 2 transistor: collector --> FOCUS wire,    emitter --> camera GROUND wire
```

(Ready-made boards have the resistors on board: wire GPIO 17 / 27 to their inputs IN1
and IN2, Pi ground to their GND, and the camera wires to the output pairs.)

On the 2.5 mm plug used by the X-T5 (and Canon's E3 socket) the usual layout is
**tip = shutter, ring = focus, sleeve = ground**. Check with a multimeter, camera
on: the tip and ring each read about 3 V against the sleeve. The collector goes to
the wire with the voltage. If the camera doesn't fire, swap the collector and emitter
of that channel.

Brands: **Fujifilm** X-T5 and most X/GFX bodies have the 2.5 mm socket (some smaller
bodies take a 2.5-to-3.5 mm adapter). **Canon**: 2.5 mm E3, or the 3-pin N3 socket
through an N3 cable. **Nikon**: the MC-DC2 or 10-pin socket through a cut-off cable
for it. **Sony**: many newer bodies only take USB or Bluetooth remotes, which this
can't drive.

**On the card:** exposure (Bulb), the time the camera needs to **write a frame**
(Multicammer waits that long before the next one), and the GPIO numbers (17 and 27
above; -1 if you don't wire the focus line). **Fire test shot** fires it once. Turn
off the camera's long-exposure noise reduction, or it spends as long again on a dark
frame after each shot (or set the write time to cover it). Each frame is logged in
`date/object/label/frames.csv` with its start time, so set the camera's clock to
match the Pi to pair the files up later.

Tested in simulation: a camera with a simulated focuser and filter wheel autofocused
at Start, refocused after a 0.5 °C drop and after a simulated flip, cycled L, L, R
with a focus offset for R and put each filter in its own folder. A photo camera on
simulated GPIO fired in the same dither windows. INDI's own focuser, filter wheel and
rotator simulators connected and moved through the INDI path. ZWO's EAF/EFW/CAA
drivers could not be run here, so `accessory_test.py` on the Pi is their first test.

---

## 14. How it talks to the ASIAir (ZWO notes)

The ASIAir runs ZWO's own guider (it introduces itself as `"ASI AIR guider"`),
which speaks a PHD2-style JSON dialect on **TCP port 4400**, one JSON message per
line. What was found by probing it:

| Request | ASIAir's answer |
|---|---|
| `test_connection` | works: ZWO's own keep-alive. The ASIAir **hangs up on a client that stays silent for about 15 s**, so Multicammer sends it every few seconds |
| `get_app_state` | works: `Stopped`, `Guiding`, and so on |
| `get_lock_position` | works: where the guide star is held. A jump of a few pixels is a dither; hundreds of pixels is a new guide star |
| `get_pixel_scale`, `get_exposure`, `get_connected`, `get_paused`, `get_calibrated` | work |
| `get_settling`, `get_profile`, `get_cooler_status` and many other PHD2 requests | "method not found" |

So Multicammer finds dithers two ways: from the settle events, once it has seen
them (section 7), and always from jumps of the lock position (the "lock-only" mode).
It only asks questions and never sends a command that changes the guider, except
the optional **Dither now** button of the test helper in section 10B.

Other ZWO details worth knowing:

- **Camera power.** The camera's 12 V input only runs the cooler; its electronics
  draw power over USB. A weak Pi supply makes cameras, the EAF or the EFW drop
  out at random. Use the 5 A supply, and a powered USB 3 hub for more devices.
- **Cameras are told apart by serial number**, which ZWO's camera library gives
  (Multicammer reads it directly, because the common Python wrapper doesn't). The
  library wants the camera's own ID number rather than its place in the list.
- **The first temperature reading** after connecting is exactly 0.0 °C, before the
  sensor has measured. Multicammer ignores it.
- **The cooler ramps up slowly** (a few % of power per minute at first), so allow
  several minutes to reach −10 °C, or press **Cool now** while you set up.
- **ZWO's EAF, EFW and CAA libraries** on Linux need the system's `libudev` loaded
  first; Multicammer does that for you.
- The ZWO drivers come from the [indi-3rdparty](https://github.com/indilib/indi-3rdparty)
  project's copies of ZWO's SDK; `install.sh` downloads them, so nothing of ZWO's
  is included here.

---

## 15. Credits

- Written by Justus Verhagen with Claude Opus 5.5.
- ZWO for the ASI camera, EAF, EFW and CAA SDKs, and the INDI project for its
  drivers and packaging of them.
- The guider protocol follows PHD2's event server, which ZWO's guider imitates.
- More apps: [justusverhagen.com](https://justusverhagen.com).

