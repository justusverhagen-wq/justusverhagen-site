# HRTFbuilder: help and guide

**HRTFbuilder** computes a personal head-related transfer function (HRTF) from a 3D scan of your head and shoulders, right in your web browser. Nothing is uploaded: the scan and all results stay on your computer.

By Justus Verhagen (with Claude Opus 5.5) · [justusverhagen.com](https://justusverhagen.com) · [Open HRTFbuilder](index.html)

The method follows [Mesh2HRTF](https://mesh2hrtf.org) by H. Ziegelwanger, W. Kreuzer, P. Majdak, F. Brinkmann and colleagues: a boundary element (BEM) simulation on a scanned mesh, with a small vibrating patch at each ear canal and reciprocity, so one solve per frequency gives every direction at once.

**Contents:** [Quick start](#quick-start) · [1. Getting a good scan](#1-getting-a-good-scan) · [2. Using the app](#2-using-the-app-step-by-step) · [3. Exports](#3-exports) · [4. Accuracy and limits](#4-accuracy-and-limits) · [5. Troubleshooting](#5-troubleshooting) · [6. Credits and links](#6-credits-and-links)

---

## Quick start

1. **Load a scan** (STL, OBJ or PLY) in step 1. Check that the size reads about 150–200 mm ear to ear; if not, set the scan units by hand.
2. **Click three landmarks** in step 2: the left ear canal entrance, the right ear canal entrance and the tip of the nose.
3. **Build the BEM mesh** in step 3. Check that the pink ovals cover each whole ear and that the status line shows no warnings.
4. **Run the solver** in step 4. The estimate tells you how long it will take; keep the computer awake.
5. **Look at the results:** spectra, heatmaps, ITD and ILD, and the surface pressure in the 3D view.
6. **Export** in steps 5 and 6: HRTF data, or impulse responses (HRIRs) as WAV, JSON and SOFA.

New to it? Press **Test sphere** in step 1 and run it first. HRTFbuilder then compares its own result with the exact answer for a rigid sphere and shows the difference in dB, so you can see the whole workflow in a few minutes.

---

## 1. Getting a good scan

The scan decides the quality of your HRTF more than any setting in the app. The head and shoulders can be rough, but the ears need detail of about **1 mm**, including the cavities of the outer ear: the concha, the cymba and the hollow behind the fold of the antihelix. Above about 6–8 kHz, those cavities create the spectral notches your brain uses to judge elevation and front versus back.

### What the mesh needs

- **One closed surface** of head, neck and (ideally) shoulders. HRTFbuilder closes the neck or torso cut and small holes for you, but large missing areas around the ears cannot be invented.
- **Ears as detailed as you can get them.** The ear canal itself is not needed: the model blocks the canal at its entrance, like a blocked-ear-canal measurement. Scan the concha floor up to the canal opening.
- **Hair flattened** under a thin swim cap, or gelled flat. The model treats everything as hard skin, so fluffy hair scans as noise and sound reflects off it as if it were solid.
- **No glasses, earrings or headphones.** Keep the ears free.
- **Units known.** Most scanners export in millimetres; HRTFbuilder guesses and lets you override.

### The workflow that works: a rough head pass plus close ear passes

No affordable scanner captures a whole head and fine ear detail in one go. Researchers scan the head coarsely and each ear up close, then merge the scans:

1. **Head pass:** the person sits on a swivel stool, eyes closed; the helper scans slowly all round the head, neck and shoulders.
2. **Ear passes:** one close pass per ear, from 10–30 cm, sweeping over and under the rim (helix) and into the concha from several angles.
3. **Merge:** align the passes (in the scanner's own software, or in [MeshLab](https://www.meshlab.net) or [CloudCompare](https://www.cloudcompare.org)), cut the coarse ear out of the head scan, and join the detailed ear in its place. The open-source *Pinna2HRTF* tool automates much of this for Mesh2HRTF projects.
4. **Export** as STL, OBJ or PLY and load the result into HRTFbuilder.

### Option A: an iPhone (almost free)

Use the **front Face ID camera (TrueDepth)**, not the rear LiDAR. A 2026 study comparing phone methods for Mesh2HRTF found LiDAR too coarse for ears, and TrueDepth the best balance of effort and detail, with ear dimensions within about 0.2 mm of a dedicated handheld scanner.

- **Apps:** *Heges 3D Scanner* (free download; scanning and export $7.99, one-time) at its 0.5 mm precision setting, or *EM3D: Ethan Makes 3D Scanner* by Brawny Lads (free to scan; STL export $6.99, one-time). Prices are from the US App Store in December 2026.
- **Seeing the screen:** the front camera faces the ear, so the person holding the phone can't see its screen. Heges's *Share Screen* and EM3D's *Mirror Saver* show the live view on a second iPhone or iPad.
- **Older is better here:** Heges's developer notes that the TrueDepth camera from the iPhone 13 onward gives slightly lower accuracy, and recommends an iPhone 12 or older. A used iPhone 11 or 12 kept just for scanning is a cheap upgrade.
- **Check before you pay:** scan one ear twice with each app and compare the meshes. Keep the app whose repeat scans agree best around the concha.

### Option B: a scanner with blue laser lines for the ears (recommended)

For the best ear detail, use a handheld scanner that combines an **infrared mode** for the head with **blue laser lines** for the ears. Blue laser lines resolve finer detail at close range than infrared light, and short-wavelength blue light stays near the surface of skin instead of scattering into it, so the lines stay sharp on the ear's thin folds.

**Eye safety comes first.** These lasers are low-power (the Einstar 2's laser is listed as Class 2), but never shine them near open eyes:

- Scan the **head and face in infrared mode only**.
- Use the **blue laser only for the ear passes**, with the person's eyes **closed and covered** by something opaque, such as a blackout sleep mask, or cotton pads under black tape. Dark eye make-up is not protection.
- Covering the eyes costs nothing acoustically: the area around the eyes barely affects the HRTF.

**Markers for the laser passes.** Most blue-laser modes track the scanner's position with small reflective marker stickers:

- Put 3 mm markers on **skin over bone** in an irregular ring **2–6 cm around each ear**: the cheek in front of the ear, the bone behind it, the temple and the upper neck.
- **Never put markers on the ear itself.** The software fills the small hole under each marker, which is harmless on the cheek but would change the ear's shape.
- Stick them to skin, not to a swim cap, which can slide.
- Record the markers during the infrared head pass too, so the ear passes align to the head automatically.

### The five scanners most likely to work (under about $1,000)

Ranked for this head-plus-ears workflow with blue-laser ear passes. Prices and software notes as of December 2026: check current prices, and download each scanner's free software and make sure it runs on your computer **before** you buy. No consumer scanner has yet been validated for HRTF simulation, so this ranking is a judgement from specifications, software support and reviews.

| # | Scanner | Approx. price | Blue laser | Markers for laser passes? | Notes |
|---|---|---|---|---|---|
| 1 | **Shining3D Einstar 2** | $850–1,050 | 17 lines | Yes | Infrared mode for the head, laser mode for the ears; laser resolves down to 0.05 mm from 100 mm away. Mac software needs macOS Tahoe 26.2 or later, an M1 Mac or newer, 16 GB RAM. |
| 2 | **Creality Pika** | $604–699 | 7 parallel lines | No, when plugged in by cable | Laser about 0.03 mm, infrared about 0.1 mm. Marker-free laser scanning is a real plus for ears. Creality recommends an M3 or newer Mac with 32 GB; some users report software connection problems. |
| 3 | **Revopoint POP 4** | about $713 | 30 crossing lines | Likely | Small, close-range scanner with infrared face modes. Plan on markers for the laser passes. |
| 4 | **Shining3D Einstar (original)** | $600–860 | None | n/a | Infrared only, but made for people, with a hair mode. The safe choice if you don't want lasers. |
| 5 | **Creality CR-Scan Otter** | $720–800 | None | n/a | Four infrared cameras cover both ear and head distances; some users report calibration problems. |

### Option C: an ear impression

No optical scanner fully sees behind the antihelix fold or deep into the concha. An audiologist can take a silicone ear impression (the kind used for custom in-ear monitors). Scan it with any small-object scanner and align it into the ear scan to fill the hidden parts.

### Check your scan before you simulate

- **Scale:** measure your ear length with a ruler and compare it with the mesh.
- **Repeatability:** scan one ear twice. If the cavities look different each time, the scan is not capturing them.
- **Test object:** the [KEMAR mesh for Mesh2HRTF](https://sourceforge.net/p/hrtf-examples/code/ci/master/tree/Kemar_for_Mesh2HRTF/) is a known shape. Running it through HRTFbuilder and comparing with published KEMAR HRTFs shows what the app gets right.

---

## 2. Using the app, step by step

### Step 1: Scan

Load an STL, OBJ or PLY file. The status shows the vertex and triangle count and the size in mm. **Scan units** are detected automatically; if the size looks wrong (a head is about 150–200 mm wide), choose the unit by hand. Your landmarks are kept when you change units.

**Test sphere** loads a rigid sphere of radius 87.5 mm with the landmarks already set, for a quick check of the whole workflow against the exact solution.

### Step 2: Landmarks

Press **Left ear**, **Right ear** or **Nose tip**, then click that spot on the scan. Pick the **centre of each ear canal entrance**, where a blocked-ear-canal microphone would sit. The app then sets up the head coordinate system: origin midway between the ears, x forward, y to the left, z up. Azimuth runs from 0° (front) through 90° (left); elevation is positive upward.

Warnings appear if left and right look swapped, or if the ear-to-ear distance isn't plausible for a head (usually wrong units).

### Step 3: BEM mesh

The app rebuilds your scan into a mesh the solver can use: fine around the ears, coarser further away.

| Setting | Default | What it does |
|---|---|---|
| Pinna element size | 2.5 mm | Element size inside the pinna zones. Should be no larger than the thinnest cartilage (about 2–3 mm), or thin folds collapse. |
| Ear source patch radius | 3 mm | Size of the small vibrating patch at each ear canal that acts as the source (reciprocity). |
| Pinna zone height × width × depth | 79 × 51 × 72 mm | The pink ovals drawn in the 3D view. Adjust until each oval covers the whole ear. |
| Zone centre above / behind canal | 5 / 14 mm | Shifts the ovals, since the canal sits near the front-lower part of the ear. |
| Mid zone valid up to | 7000 Hz | Sets the element size in the mid zone (8 elements per wavelength by default). |
| Mid zone radius from canal | 66 mm | How far from each canal the mid-zone element size applies. Must reach past the ovals. |
| Grading slope beyond | 0.15 | How fast elements grow with distance beyond the mid zone. |
| Coarsest element | 8 mm | Largest element size (torso, back of the head). 15–25 mm is plenty for the torso and makes the solve much faster. |
| Elements per wavelength | 8 | Accuracy rule: 8 gives within about 1 dB on the test sphere. |

**Use mesh as-is** skips the rebuilding, for a mesh you have already prepared elsewhere. **Keep only the largest piece** removes loose fragments; untick it if an ear was scanned as a separate shell.

After building, the status reports the element count, the frequency the mesh is accurate to, and any problems. A summary line explains the three zones and tells you when settings have changed since the last build.

### Step 4: Solve

Choose the frequency range, number of frequencies, direction grid, parallel workers and memory limit, then press **Run**.

- **Time:** the estimate shown before you run is rough; the live estimate during the run becomes accurate after the first few frequencies. Time grows with the square of the element count: 30% fewer elements makes each frequency about twice as fast. A detailed 17,000-element mesh can take a few hours; 8,000–10,000 elements, under an hour.
- **Memory:** each worker holds its own matrix, about (elements)² × 8 bytes, so 10,000 elements need about 0.8 GB per worker. Keep the memory limit at no more than about half your RAM.
- **Workers:** use about one per performance core, leaving one or two free.
- **Direction grid:** costs almost nothing. All directions come from the same solve, so a 2° grid adds only a few percent to the run time.
- **Keep the computer awake** during long runs (on a Mac, run `caffeinate -i` in Terminal), and don't reload the page: a reload loses the results.

### Results

- **Magnitude at the selected direction:** left and right ear spectra, with the rigid-sphere model dashed for comparison.
- **Heatmap:** left ear across all azimuths at one elevation, or around the median plane (front, overhead, back).
- **ITD and ILD around the head:** interaural time difference (phase, ≤ 500 Hz) and level difference (band mean).
- **Solver check:** iterations per frequency. A sharp rise means you are above the mesh's valid frequency.
- **3D view:** the scan, the BEM mesh (ear patches in pink), and the surface pressure for a source in the left ear at the selected frequency.

---

## 3. Exports

All file names include the sample rate and filter length where relevant, for example `hrir_set_44.1kHz_512taps.wav`.

| Button | What you get |
|---|---|
| **HRTF data (JSON)** | Complex HRTFs for the whole solved grid, in the e<sup>+jωt</sup> convention (ready for an inverse FFT). |
| **MATLAB converter: JSON → SOFA** | A small MATLAB script (no data) that turns the HRTF JSON into a SOFA file with the SOFA Toolbox. |
| **BEM mesh (OBJ)** | The solver's mesh, in mm, with "Left ear" and "Right ear" material groups. |
| **Full-res mesh for Mesh2HRTF (OBJ)** | Your aligned scan at full resolution, for a full-band Mesh2HRTF run. |
| **Export HRIRs, these directions** | A 32-channel float WAV (16 directions × left/right: channel 2k is the left ear and 2k+1 the right ear for direction k), plus JSON and SOFA. |
| **Export HRIRs, whole solved grid** | JSON and SOFA with every solved direction. |

The direction list is prefilled with a 16-channel layout: L/R pairs at ±30°, ±60°, ±90°, ±120° and ±150° at ear level and ±30° and ±90° at 40° elevation, then centre speakers at 0° (ear level) and 0° at 45° elevation. Edit it freely, one "azimuth, elevation" per line.

**How the impulse responses are made:** the solved spectra are resampled onto a linear frequency grid. Below the lowest solved frequency they ease to 0 dB; above the mesh's valid frequency they cross-fade over one octave into the rigid-sphere model. Each response is minimum-phase, with the ear's delay added back as an exact fractional delay, plus a fixed 1 ms base delay so no delay is negative. The SOFA files use the standard *SimpleFreeFieldHRIR* convention and were checked with an independent SOFA reader.

---

## 4. Accuracy and limits

- **The solver** matches the exact rigid-sphere solution to about 0.1–0.3 dB RMS with 8 elements per wavelength.
- **In a browser,** a dense solver handles roughly 5,000–20,000 elements, which covers a head and torso up to about 6–10 kHz. That captures ITD, ILD, head shadow, torso reflections and the first concha resonance, but not the 8–16 kHz pinna notches that matter most for elevation and front/back.
- **Above the valid frequency,** HRIRs continue with a smooth rigid-sphere model: good for left/right and externalisation, without your own pinna notches.
- **Full band:** export the full-resolution mesh and run [Mesh2HRTF](https://mesh2hrtf.org), whose fast solver reaches 20 kHz with about 1 mm elements at the ears.
- **Above about 8 kHz, the scan sets the accuracy:** ear cavities need sub-millimetre detail.
- **Not modelled:** hair (treated as rigid), clothing, and the ear canal (blocked at its entrance).

---

## 5. Troubleshooting

| Message or problem | What to do |
|---|---|
| "Between the ears is not a human head" | The scan units are wrong. Choose the unit the app suggests in step 1; your landmarks are kept. |
| "Ear landmark is not on the scan surface" | It was probably picked on a piece removed by "Keep only the largest piece". Untick that box, or merge the ear into the head mesh first. |
| "The BEM mesh smoothed over that spot" | The landmark is deep in the canal or concha. Lower the pinna element size, or click nearer the canal opening. |
| Many non-manifold edges | Thin parts of the pinna are thinner than the elements. Lower the pinna element size (2 mm) and check that the ovals cover the whole ear. A few repaired edges are harmless. |
| "The mid zone doesn't reach past the pinna ovals" | Make the mid zone radius larger. |
| Fewer workers used than set | The memory limit is reached. Raise the limit (up to about half your RAM) or use fewer elements. |
| Run very slow | Most elements usually come from a small coarsest-element setting. Try 15–25 mm. |
| Export HRIRs says "solver still running" | Wait for "Finished" in the log, or press Stop to export what is done. |
| "SOFA could not be written" | The SOFA library couldn't load (it needs an internet connection the first time). The WAV and JSON are still saved; use the MATLAB converter instead. |

---

## 6. Credits and links

- **Method:** [Mesh2HRTF](https://mesh2hrtf.org) by H. Ziegelwanger, W. Kreuzer, P. Majdak, F. Brinkmann and colleagues · [Mesh2HRTF wiki](https://github.com/Any2HRTF/Mesh2HRTF/wiki) · [KEMAR mesh for Mesh2HRTF](https://sourceforge.net/p/hrtf-examples/code/ci/master/tree/Kemar_for_Mesh2HRTF/). HRTFbuilder follows their approach but is an independent implementation, not their code.
- **Libraries:** [three.js](https://threejs.org) for the 3D view; [h5wasm](https://github.com/usnistgov/h5wasm) for writing SOFA files.
- **Author:** Justus Verhagen, with Claude Opus 5.5 · [justusverhagen.com](https://justusverhagen.com)

HRTFbuilder is an experimental tool, offered as is. Treat its results as an approximation of your HRTF, and check them by listening.
