# HallconvolverMEGA: help and guide

**Hall convolver Mega** turns a stereo recording into an immersive concert-hall presentation. The original stereo plays unchanged on the front pair, while up to 22 surround channels each get the music convolved with a directional room impulse response (RIR) of a real hall. "Mega" adds an optional dereverb pre-pass: the surround feed can be cleaned of the recording's own hall reverb before your chosen hall's reverb is added.

By Justus Verhagen (with Claude Opus 5.5) · [justusverhagen.com](https://justusverhagen.com) · [Open Hall convolver Mega](index.html)

**Contents:** [What you need](#what-you-need) · [Quick start](#quick-start) · [Speaker layout](#speaker-layout-and-outputs) · [1 Output engine](#1-output-engine-and-headphone-monitor) · [2 Source](#2-source) · [2b Dereverb](#2b-dereverb-the-surround-feed) · [3 RIRs](#3-room-impulse-responses) · [4 Mix](#4-mix) · [5 Offline render](#5-offline-render) · [6 Hall model](#6-hall-model-ray-traced-directional-rirs) · [Troubleshooting](#troubleshooting) · [Credits](#credits)

---

## What you need

- **Google Chrome** on a Mac or PC. The app uses Chrome's Web Audio features (audio worklets, multichannel output, folder access). Other browsers may play only two channels or block parts of the app.
- **A multichannel audio interface** (for example a MOTU 24-output unit) with one amplified speaker per output, or just **headphones** using the binaural monitor.
- **Music files** (WAV, FLAC, AIFF, MP3, M4A, OGG, Opus), a **live input** from the interface, or **Apple Music** routed through a free virtual cable.
- **On a Mac:** in *Audio MIDI Setup*, select your interface, choose *Configure Speakers* and set a multichannel layout. Chrome only offers as many outputs as macOS's speaker configuration allows. That menu stops at 16 channels; more channels need an extra system step.

Latency doesn't matter for listening to recordings, so the app favours stability: large buffers by default, and an offline render for perfect, dropout-free files.

---

## Quick start

1. **Section 1:** choose your output device (press *Show device names* once so Chrome reveals the names), set *Convolved channels* (default 16) and *of which median (C)* (default 2), and press **Start / restart engine**. Use **Test outputs** to check each speaker.
2. **Section 6:** pick a hall from the list (98 concert halls and opera houses from Beranek's book, plus two generic models) and press **Ray-trace & load into channels**. Or load your own RIR set in section 3.
3. **Section 2:** press **Select folder…** or **Select files…** and press **▶ Play**.
4. **Section 4:** balance *Front level* and *Surround level* (surrounds start at −12 dB) and set *Master*.
5. **Optional:** in **2b**, tick *Dereverb the music that feeds the hall RIRs* and press **Apply to whole list** for an album.
6. **Optional:** in **5**, render a track to a multichannel or binaural WAV for perfect playback anywhere.

No speakers yet? Tick **Headphone monitor (binaural)** in section 1 to hear the whole hall on headphones.

---

## Speaker layout and outputs

- **Outputs 1 and 2 are the front pair:** the original stereo, with no convolution, high-pass or delay; only its level and the master volume apply.
- **Convolved channels start at output 3**, as left/right pairs: **odd outputs are left, even outputs are right.**
- **Median (C) speakers** (on the centre line, azimuth 0° or 180°) take the outputs after the pairs and are labelled C.
- **Directions:** azimuth 0° = stage, 90° = left, 180° = behind, 270° = right; positive elevation = up.

Default layout for 16 convolved channels with 2 median speakers:

| Outputs | Direction (azimuth / elevation) |
|---|---|
| 3 / 4 | 30° / 0° (L) · 330° / 0° (R) |
| 5 / 6 | 60° / 0° · 300° / 0° |
| 7 / 8 | 90° / 0° · 270° / 0° |
| 9 / 10 | 120° / 0° · 240° / 0° |
| 11 / 12 | 150° / 0° · 210° / 0° |
| 13 / 14 | 30° / 40° · 330° / 40° |
| 15 / 16 | 90° / 40° · 270° / 40° |
| 17, 18 (C) | 0° / 0° · 0° / 45° |

Edit any direction in the section 3 table so it matches where your speakers really are, then re-run the hall model (it pans to these directions).

---

## 1. Output engine and headphone monitor

| Control | What it does |
|---|---|
| Output, Sample rate | The interface to play through, and its sample rate (44.1–96 kHz). Match the rate set in Audio MIDI Setup. |
| Buffer | *Large (most stable)* is the default; smaller buffers lower latency but risk dropouts. |
| Convolved channels / of which median (C) | How many surround channels, and how many of them sit on the centre line. Changing either resets the default directions and outputs (loaded RIRs, gains, high-pass and delay settings are kept). |
| Start / restart engine, Test outputs | Starts audio; the test plays a signal on each output in turn and says whether it is left, right, centre or front. |
| Headphone monitor (binaural) | Renders all speakers to headphones with an HRTF. |
| HRTF | *KEMAR (MIT)* measurements, or your own from [HRTFbuilder](../hrtfbuilder/): choose *From HRTFbuilder…* and pick its export (`hrir_grid.json`, or `hrir_set.json` with its WAV, or the ZIP). The choice is remembered. |
| diffuse-field EQ, front pair ±°, headphone trim, limiter | Tone balance for headphones, the angle of the virtual front pair, a level trim (default −6 dB) and a safety limiter with a peak meter. |

---

## 2. Source

- **Music folder / file:** *Select folder…* loads every audio file in a folder and its subfolders; *Select files…* loads chosen files. Use the playlist, *◀︎ Prev* / *Next ▶︎*, *Repeat list* and the position slider. *Decoded playback* is a fallback if a file won't stream.
- **MOTU USB input:** plays whatever arrives at the chosen input pair. If Chrome only shows inputs 1–2, route the pair you want to 1–2 in MOTU's CueMix or web app.
- **Apple Music:** a browser can't tap Apple Music directly, so route it through a free virtual cable:
  1. Install *BlackHole 2ch* (existential.audio/blackhole).
  2. In Audio MIDI Setup, set BlackHole to the same sample rate as the app.
  3. In Apple Music or macOS Sound, set the output to *BlackHole 2ch* (not the interface, or you'll also hear it dry).
  4. Choose BlackHole in the app and press *Start Apple Music capture*. Apple Music's volume slider is then the input level.
- **Input gain** trims the level of any source.

---

## 2b. Dereverb the surround feed

Most classical recordings already contain the recording hall's reverb. Adding a second hall on top can sound muddy, so Mega can feed the surround convolvers a **dereverbed copy** of the music. The front pair always keeps the original recording.

- **Turn it on** with *Dereverb the music that feeds the hall RIRs*. Compare with *Original feed* / *Dereverbed feed*; *Match level* keeps the surround level equal when you switch.
- **Presets:** *Gentle*, *Mild*, *Strong* and *Surround* (the default and suggested start). Stronger settings than you'd use on the front pair usually stay inaudible here, because the feed is smeared again by the hall RIRs and arrives from diffuse directions.
- **Hall decay:** the dereverb needs the recording hall's decay time per octave band, measured from the music itself. *The whole list (pooled, best)* measures the decays after clean stops across every track in the list (one album, one hall) and uses one pooled estimate; *each track on its own* treats tracks separately.
- **Processing** runs in the background, faster than real time: when a track is played, for the next track ahead of time (*Prepare next track*), or for every track with **Apply to whole list**. *Wait for it before playing* holds playback until the dereverbed feed is ready; otherwise playback starts with the original and switches over.
- **Storage:** results are kept on disk in this browser (16-bit, about 10 MB per stereo minute) and found again when you reopen the same files. Changing a setting makes a new version. *Clear stored tracks* deletes them all.
- **Timing:** the dereverbed feed is sample-locked to the original and its processing delay is removed, so the surrounds stay exactly in time with the front pair.

---

## 3. Room impulse responses

- **Load set…** loads RIR files (WAV, FLAC, AIFF), sorted by name:
  - one file per channel → channels 1…N (a stereo file = the responses to the left and right source; a mono file is used for both);
  - 2×N mono files → consecutive left-source/right-source pairs;
  - one multichannel file → N mono channels, or K×N channels for K stage sources, using the chosen *file layout*.
  For a set exported by this app, select its WAV: directions, outputs and stage sources are restored (older exports also need their TXT).
- **Generate demo RIRs** makes a quick synthetic set; **Clear** empties the table. Or generate real halls in section 6.
- **Stage sources:** with 2 sources, each output = L∗h<sub>L</sub> + R∗h<sub>R</sub>. With 3, 5 or 7, the stereo signal is first split into one feed per stage position (energy-preserving, about 21 ms extra latency, taken from the RIRs' silent start). *Play with* chooses how many to use; *Recording type* and *spread* tune the split to how the recording was made (pan-potted/coincident, mixed, near-coincident or spaced).
- **Shared late tail after 150 ms:** with 3, 5 or 7 sources, only the first 150 ms is convolved per source and the long tail is shared, which saves a lot of processing.
- **Max IR length** (default 4 s), **Trim tail below −80 dB** and **Normalize** (one common gain, keeping level differences between channels).
- **Per channel:** output, azimuth, elevation, **high-pass** (linear-phase, 48 dB/octave Linkwitz–Riley shape, −6 dB at the cutoff, 20–400 Hz, 0 = off), **delay** (0–20 ms), gain (double-click = 0 dB), mute and solo. *Set all high-pass* and *Set all delays* change every channel at once.

---

## 4. Mix

*Front level*, *Surround level* and *Master*, each with a mute. Surrounds start at −12 dB and master at −6 dB. Raise the surrounds slowly until the hall feels present without the front image blurring.

---

## 5. Offline render

**Render music file → multichannel WAV** renders the selected track with the current RIRs, gains, mutes and routing, faster than real time, then downloads a 24-bit WAV with one channel per output, ready to play through your interface from any multichannel player. Rough size: 16 channels × 5 minutes ≈ 640 MB.

- *Normalize output peak to −1 dBFS* avoids clipping.
- *Binaural stereo (headphones)* renders a two-channel headphone version instead.
- With the dereverbed feed selected in 2b, the convolved outputs use it, and the file name ends in `_derev`.

---

## 6. Hall model: ray-traced directional RIRs

Choose a hall and the app loads its geometry, materials, measured reverberation targets and a recommended seat; every field stays editable.

- **Halls:** 98 concert halls and opera houses drawn from the plans, sections and data in Leo Beranek's *Concert Halls and Opera Houses* (for example Amsterdam Concertgebouw, Boston Symphony Hall and the Vienna Musikverein), plus a generic hall with stage and balconies and a simple box. The diagram shows the plan and long section with sources, listener and a critical-distance circle.
- **Targets and absorption:** reverberation time per octave band (125 Hz–4 kHz). *Calibrate absorption* scales absorption per band to hit the targets; *Match the tail exactly* corrects the decay at the listener; *Air absorption above 4 kHz* depends on humidity.
- **Sources and listener:** source position and height, how many stage sources to generate (2, 3, 5 or 7) and their spacing; listener position and ear height.
- **Simulation:** rays per source, IR length, the image-source part (early reflections up to *max order*, default 3), panning sharpness, and *Seat dip & grazing loss over audience*.
- **Ray-trace & load into channels** runs the model and loads the result. The table then shows reverberation times (target, materials only, simulated, late slope) and IACC, early and late, against measured values.
- **Export RIR WAV** and **Export meta info (.txt)** save the set and a description of it (channel order, directions, outputs, model settings, reverberation times, IACC). *Folder* chooses where exports go.

**Method:** exact image sources for the early specular reflections (with visibility checks around the stage, risers, organ and balconies), plus stochastic ray tracing with per-material absorption and scattering and air absorption for everything later. The late part is noise shaped per octave band and direction by the ray-traced energy, then panned to your speaker directions. Geometry is made of flat surfaces, so curved and ornamental detail is represented by scattering.

---

## Troubleshooting

| Problem | What to do |
|---|---|
| Only two outputs in the list | Set a multichannel layout for your interface in Audio MIDI Setup (*Configure Speakers*), then press *Start / restart engine*. Use Chrome. |
| Device names don't show | Press *Show device names* and allow Chrome to use the microphone; Chrome only reveals names after that permission. |
| Dropouts or "audio renderer failed" | Use the *Large* buffer, fewer stage sources, a shorter *Max IR length* or the shared late tail. For perfect playback, use the offline render. |
| No surround sound | Check *Mute surrounds*, *Surround level*, per-channel mutes and solos, and that RIRs are loaded (section 3 table). |
| Surrounds sound muddy | Lower the surround level, or turn on the dereverb in 2b with the *Surround* preset. |
| A dereverbed track isn't ready | Untick *Wait for it before playing* to start with the original feed, or use *Apply to whole list* ahead of time. |
| Some features don't work inside another app's preview | Open the app in Chrome from this website; some embedded previews block audio worklets, folder pickers and downloads. |

---

## Credits

- **Hall drawings and acoustical measures:** Leo L. Beranek, *Concert Halls and Opera Houses: Music, Acoustics, and Architecture* (2nd ed., Springer, 2004).
- **HRTFs:** MIT Media Lab KEMAR measurements (Gardner & Martin, 1994), or your own from [HRTFbuilder](../hrtfbuilder/).
- **Dereverb:** the Hall Reverb Reducer engine (late-reverb model after Habets).
- **Author:** Justus Verhagen, with Claude Opus 5.5 · [justusverhagen.com](https://justusverhagen.com)

Hall convolver Mega is an experimental tool, offered as is. Start with low volume when trying new settings.
