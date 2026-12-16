# Wi-Fi Motion Intelligence Dashboard

Web dashboard that detects **presence, motion, direction, relative speed, number of entities and
activity zones** in an indoor space using only changes in the Wi-Fi signal (**CSI** and **RSSI**).

- No cameras, microphones or GPS.
- People are **anonymous, temporary tracks** (`T-0007`): never linked to identities.
- Every position is a **probabilistic estimate** with its uncertainty, never an "exact" point.
- Three modes: **DEMO** (realistic simulation, no hardware), **LIVE** (real hardware),
  **ANALYSIS** (recorded files).

The user interface is in Italian; UI labels are quoted below as they appear on screen, with an
English translation.

---

## Contents

1. [Quick start](#1-quick-start)
2. [How it works, in plain words](#2-how-it-works-in-plain-words)
3. [How it works, technical explanation](#3-how-it-works-technical-explanation)
4. [Modes and configurations](#4-modes-and-configurations)
5. [The dashboard page by page](#5-the-dashboard-page-by-page)
6. [LIVE setup — Config A (existing Wi-Fi)](#6-live-setup--config-a-existing-wi-fi)
7. [LIVE setup — Config B (ESP32 network)](#7-live-setup--config-b-esp32-network)
8. [The floor plan: where it comes from and how to write it](#8-the-floor-plan-where-it-comes-from-and-how-to-write-it)
9. [Trying LIVE without hardware (emulator)](#9-trying-live-without-hardware-emulator)
10. [Offline analysis of recorded files](#10-offline-analysis-of-recorded-files)
11. [Environment reconstruction (experimental)](#11-environment-reconstruction-experimental)
12. [Measured performance](#12-measured-performance)
13. [Requirements and manual installation](#13-requirements-and-manual-installation)
14. [API](#14-api)
15. [Data formats](#15-data-formats)
16. [Database and environment variables](#16-database-and-environment-variables)
17. [Tests](#17-tests)
18. [Troubleshooting](#18-troubleshooting)
19. [Stated limitations](#19-stated-limitations)
20. [Project structure](#20-project-structure)

---

## 1. Quick start

**Double-click `AVVIA.bat`** in the project folder.

On the first run it creates the Python environment, installs the dependencies and builds the web
interface (a few minutes, Internet required). Then it starts the server and opens the browser at
**http://localhost:8000**. To stop: `Ctrl+C` in the console window, or close it.

The system starts in **DEMO**: simulated data, usable right away without hardware.

Equivalent from PowerShell:

```powershell
.\scripts\avvia.ps1             # normal start
.\scripts\avvia.ps1 -Rebuild    # rebuild the interface (after frontend changes)
.\scripts\avvia.ps1 -Port 8080  # different port
```

Minimum requirements: Windows 10/11, **Python 3.9+** (with "Add to PATH"), **Node.js 20+**. Details in §13.

Every button, toggle and field in the interface shows an **explanation on mouse hover**.

---

## 2. How it works, in plain words

**The idea.** Wi-Fi fills the house with radio waves. Between a transmitter (router or ESP32 board)
and a receiver, the waves arrive both in a straight line and bouncing off walls, furniture and people.
The human body is mostly water and **absorbs and reflects** the waves: when a person moves, the signal
reaching the receiver changes measurably. The system does not "see" people: it measures **how much
and where** the signal is disturbed.

**An analogy.** Picture the room crossed by many invisible strings stretched between pairs of
devices (the **links**). A person walking by "plucks" the nearby strings. If you know where the
strings are and which ones vibrate, you can tell roughly where the person is: where the vibrating
strings cross.

**What it needs to work well.**
1. **Calibration**: first the system records how the signal behaves with the room **empty**. That is
   the reference: anything that deviates from it is motion.
2. **Many crossing links**: with a single link you know *that* someone is moving, not *where*. With
   6–8 devices around the space the links cross and the position becomes estimable.
3. **Device positions**: the system must know where the nodes are (coordinates in metres).
4. **Floor plan**: rooms, walls and doors are **entered by you** (Wi-Fi does not measure them); they
   are used to name zones ("Living room") and draw the map.

**What you get.**
- *Presence / motion*: yes, even with your home Wi-Fi alone (Config A).
- *Approximate position* (typical error ~1 m), *direction*, *relative speed*, *estimated number of
  people*, *most visited zones*: with the ESP32 network (Config B).
- *Who the person is*: **no**, and it is never attempted.
- *A person standing still for a long time*: often not detected (they do not disturb the signal).

**What you see on screen.** A map with the devices (diamonds), the link lines (they light up when
disturbed), a coloured "cloud" where someone is likely to be, and a dot for each estimated person
with an ellipse around it: the ellipse means *"they are inside here with good probability"*.

---

## 3. How it works, technical explanation

### 3.1 Signals

- **RSSI** (Received Signal Strength Indicator): total received power in dBm, one number per packet.
  Coarse: it reacts to people near the direct path, but it is noisy, and in Config A it arrives at 0.5–1 Hz.
- **CSI** (Channel State Information): for each OFDM packet, the complex channel response H(f) on
  each subcarrier (64 bins at 20 MHz, 52 usable). Amplitude and phase per frequency describe the
  multipath: a moving body changes path lengths and attenuations, hence |H(f)| and ∠H(f).
  ESP32 boards provide it through `esp_wifi_set_csi_rx_cb` at ~50 Hz per link.

### 3.2 Pipeline (code in `backend/app/engine`, one cycle every 200 ms)

1. **Acquisition** (`sources/`, `analysis.py`): simulator (DEMO), ESP32 UDP / host RSSI scan (LIVE),
   file replay (ANALYSIS). Each `TX→RX` link has a time buffer.
2. **CSI sanitisation** (`dsp.py`):
   - phase: unwrapping across subcarriers + removal of the linear trend (removes CFO/STO, the
     frequency and timing offsets between radios that otherwise make the phase random);
   - amplitude: per-packet normalisation (compensates AGC, automatic gain control);
   - **Hampel** filter (moving median, 3σ threshold) against outliers and corrupted packets;
   - zero-phase **Butterworth** low-pass (`sosfiltfilt`) to keep the band of human motion.
3. **Per-link features** (`link_processor.py`, 2 s window with CSI, 8 s with RSSI only):
   - **PCA** on the time × subcarrier matrix (eigenvectors of the covariance): the first component
     concentrates motion-induced variation and rejects noise that is independent per subcarrier;
   - **Doppler**: spectrum of the principal component → dominant frequency f → *relative* speed
     v ≈ f·λ/2 (λ ≈ 12.5 cm at 2.4 GHz). It is the rate of change of the path length, not the
     person's true speed;
   - amplitude variance, RSSI deviation, estimated SNR.
4. **Per-link detection**: **robust z-score** z = (x − median_baseline) / (1.4826·MAD_baseline)
   against the empty-room baseline. Hysteresis: a link becomes *active* above z = 4 and returns
   *inactive* below 2.5 (no flicker). Without calibration an adaptive baseline is used (less reliable).
5. **Spatial fusion** (`fusion.py`), a form of radio tomographic imaging (RTI):
   - floor-plan grid at 0.25 m; for each cell and each link a **sensitivity weight**: strong inside
     the Fresnel ellipse of the direct path (shadowing, decay e^(−excess/0.25 m)), weaker for
     scattering (decay e^(−excess/1.5 m)), where *excess* = d(TX,p)+d(p,RX)−d(TX,RX);
   - reciprocal links A→B and B→A are the **same physical path**: they are averaged and counted once;
   - image = matched filter of the weights with the path z-scores; multiple people extracted with
     **matching pursuit** (take the peak, subtract its contribution, repeat, max 4);
   - a peak is accepted only if supported by **≥ 2 agreeing paths**; the position covariance comes
     from the peak shape (+0.35 m minimum uncertainty); events on an isolated link = *transients*.
6. **Tracking** (`tracking.py`): constant-velocity **Kalman** filter (state x, y, vx, vy),
   measurement-to-track association with the **Hungarian** algorithm and a Mahalanobis gate
   (χ² = 9.21, 99 %), M-of-N confirmation (a track is confirmed after 3 detections), *coasting* (an
   undetected track slows down and persists for a while), maximum speed 2.5 m/s, position clamped
   to the floor plan, **temporary IDs** never reused.
7. **Classification** (`classification.py`): rules on speed and Doppler → *presenza statica*
   (static presence, < 0.2 m/s), *camminata* (walking, < 1.6 m/s), *movimento rapido* (fast motion).
   Optional **RandomForest** on the features (speed, Doppler, mean z, support, uncertainty,
   strength) with a 0.7 probability threshold: below it the category is *non determinata*
   (undetermined). Optional PyTorch CNN+GRU model in `app/ml/`.
8. **Quality** (0–100): weighted mean of nodes online, active links, SNR, sampling (packets/s versus
   nominal), calibration, hardware capability (CSI yes/no), geometry (how much the links cross).
   Every position reports its uncertainty radius (2σ).
9. **Events and storage**: new tracks, zone changes, track end, anomalies, calibration, nodes;
   stored with per-minute metrics and per-second positions (`source` = demo/live/analysis).
10. **Distribution**: JSON snapshot over the `/ws/live` WebSocket ~5 times per second.

### 3.3 Architecture

```
 ESP32 / router ──UDP 5500──┐
 host Wi-Fi card (netsh) ───┼─► sources ─► link_processor ─► fusion ─► tracking ─► classification
 simulator (DEMO) ──────────┤                                                            │
 file (ANALYSIS) ───────────┘                     storage (SQLite/Timescale) ◄──────────┤
                                                   REST /api/*  +  WebSocket /ws/live ◄──┘
                                                              │
                                    React + Tailwind + Recharts + Three.js (browser)
```

Backend: Python, FastAPI, NumPy/SciPy, scikit-learn. Frontend: React + TypeScript, Tailwind,
Recharts (charts), Canvas 2D (map), Three.js (3D). Firmware: C, ESP-IDF 5.

---

## 4. Modes and configurations

Selected at the top right (`DEMO / LIVE / ANALYSIS` and `CFG A / CFG B`). Switching is immediate.

| Mode | Source | Data label |
|---|---|---|
| **DEMO** | physical simulator: multipath, direct-path blocking, reflections, walls (4.5 dB), micro-motion, hardware impairments (CFO/STO/AGC), packet loss, interference; people moving between rooms through the doors | badge **DATI SIMULATI** (simulated data); on first start it generates 14 days of simulated history |
| **LIVE** | real hardware | badge **DATI REALI** (real data) |
| **ANALYSIS** | uploaded file | badge **DATASET OFFLINE** |

Data from the three sources is always kept separate (storage, charts, exports).

| | Config A — existing Wi-Fi | Config B — dedicated ESP32 network |
|---|---|---|
| Hardware | existing router/APs + the PC's Wi-Fi card | 4–8+ ESP32 boards with the provided firmware (+ router) |
| Data | RSSI of visible APs only, 0.5–1 Hz | CSI 52 subcarriers + RSSI, ~50 Hz per link |
| Detects | presence / marked changes | presence, motion, direction, relative speed, count, zones |
| Localises | **no** (stated in the UI) | yes, probabilistic, with ≥ 3 crossing links |

---

## 5. The dashboard page by page

### 5.1 Always-visible elements

- **Left menu**: the pages. The logo at the top collapses/expands the menu.
- **Top bar**: page name · **state** · **data source** · status message · mode and configuration
  selectors · connection icon with **cycle time** (processing ms) · clock.
- **State**: *operativo* (operational, all fine), *degradato* (degraded: works with limits — not
  calibrated, nodes offline, few links), *calibrazione* (baseline in progress), *nessun dato* (no
  recent packets: nodes off or network/firewall issue), *analisi offline* (offline analysis).
- **Banners**: during calibration (progress bar); in LIVE, where the floor plan comes from (entered
  by hand, or a placeholder still to configure).

### 5.2 Centro di controllo (Control centre)

**Indicators (top row)**

| Indicator | Meaning |
|---|---|
| Access point attivi (active APs) | online transmitters (TX or TX+RX) · nodes online / total · links acquiring |
| Entità rilevate (detected entities) | confirmed tracks now, with estimate range (min–max) |
| Eventi movimento / min (motion events / min) | events in the last 60 s |
| Intensità variazioni (change intensity) | mean link z (0–2 calm, > 3 marked motion, orange) |
| Qualità rilevamento (detection quality) | 0–100 index (see §3.2 point 8) |
| Ultimo evento (last event) | type and how long ago |
| Stato sistema (system state) | same as the top badge, with explanation |

**Map**: floor plan with rooms and walls; diamonds = nodes (square = router/AP); lines = links
(dashed and red if the node is offline, bright when disturbed); cloud = presence probability;
coloured dots = tracks with ID and uncertainty ellipse. Controls: *Heatmap live* (instantaneous
probability) / *Attività cumulata* (accumulated activity, last minutes) / *Off*; toggles *Link*,
*Copertura* (coverage), *Ground truth* (DEMO only: true position of the simulated people). Click a
track for details.

**Pannello real-time** (real-time panel): mode, data source (CSI+RSSI or RSSI only), localisation
(active / unavailable), calibrated links, **quality components** (green/yellow/red bars: they show
what to improve) and the limitations of the current configuration.

**Tracce attive** (active tracks): ID, zone, speed, direction (N, NE, E, … with N = top of the map),
dwell time, confidence. Click a row to highlight it on the map.

**Segnale del link** (link signal): chart of the link chosen in the drop-down (● = disturbed now).
Tabs: *RSSI* (dBm over time), *Ampiezza CSI* (CSI amplitude: mean and variance), *Fase* (sanitised
phase of 2 subcarriers), *Sottoportanti* (instantaneous profile across the 52 subcarriers).

**Attività nel tempo (2 min)** (activity over time): intensity and number of entities.
**Variazioni per link** (per-link changes): z-score bar for each link (click = show that link).
**Timeline eventi** (event timeline): *Nuova traccia* (new track), *Cambio zona* (zone change),
*Traccia terminata* (track ended), *Inizio/Fine attività* (activity start/end), *Anomalia* (strong
change not explained by a track), *Transitorio* (event on a single link, discarded as a position),
*Nodo* (node online/offline), *Calibrazione*.

### 5.3 Mappa spaziale 2D (2D spatial map)

The full-screen map with all layers that can be toggled: *Planimetria e zone* (floor plan and zones;
rooms are coloured by activity), *Aree di copertura radio* (radio coverage), *Collegamenti TX↔RX*
(links), *Zone di sensibilità (ellissi di Fresnel)* (sensitivity zones), *Traiettorie* (recent
trails), *Ellissi di confidenza 2σ* (area with ~95 % probability), *Ground truth* (DEMO).
On the right: **activity per zone** (% of time with presence) and **track details** (click a
marker) or **link signal** (click a link). Hovering the map shows coordinates and information about
the object under the cursor.

### 5.4 Vista 3D (3D view)

Same scene in 3D: extruded walls, nodes at their real height, links, tracks as columns with trails,
heatmap on the floor. Mouse: drag = rotate, wheel = zoom, right button = pan.
Toggles: Link, Traiettorie (trails), Heatmap.

### 5.5 Tracking entità (entity tracking)

Full table: temporary ID, state (*in movimento* = detected now, *posizione mantenuta* = recently
undetected, predicted position), estimated position ± uncertainty, zone, direction, relative speed,
dwell time, activity, ML category, number of supporting links, confidence. Selecting a track shows
its **movement history** on the floor plan and its **X/Y coordinates over time**. Tracks disappear
after a period without detections; an ID is never reassigned.

### 5.6 Rete di sensing (sensing network — configuration)

- **Configurations A/B**: description and which one is active.
- **Registered nodes**: ID, type, role (TX/RX/TX+RX), **editable X/Y/Z** coordinates (then the Save
  button), IP, state (online/offline), RSSI, sampling (Hz), CSI (active/inactive/unsupported), last
  contact, clock offset. Actions: **signal quality test**, **removal**. A warning appears if a node
  lies outside the floor plan.
- **Placement**: drag nodes on the map to move them (then Save in the table).
- **Ricerca dispositivi** (device discovery): Config A = Wi-Fi networks visible from the PC;
  Config B = ESP32 nodes sending packets (and the router, recognised by its MAC).
  **Sincronizza** (synchronise): aligns the node clocks.
- **Dispositivi scoperti** (discovered devices): for each one X/Y/Z, role and **Registra** (register).
- **Registrazione manuale** (manual registration): ID (for ESP32 = the firmware `WMI_NODE_ID`),
  type, role, IP, X/Y/Z.
- **Test qualità segnale** (signal quality test): for each link of the node packets/s, loss %, mean
  RSSI ± deviation, SNR, with a verdict (*ottimo* / *sufficiente* / *scarso* = excellent / fair /
  poor) and advice.
- **Calibrazione**: duration (3–120 s) and **Avvia calibrazione** (start calibration — empty room!);
  calibrated links x/y.
- **Planimetria ambiente live (JSON)**: floor-plan editor (§8), LIVE only.

### 5.7 Ricostruzione ambiente (environment reconstruction)

Experimental estimate of walls/doors/rooms from trajectories (§11). Period (1 h, 6 h, 24 h, 7 days),
**Ricalcola** (recompute), layers (visited space, estimated rooms, current floor plan, nodes),
**Esito** (outcome) panel with quality, verdict, radio check and (in DEMO) comparison with the true
floor plan. **Usa come planimetria** (use as floor plan) is enabled only in LIVE and only if the
estimate is reliable.

### 5.8 Analytics & storico (analytics and history)

Choose the **source** (Demo/Live) and **period** (24 h, 7 days, 30 days). Charts: trend of events
and entities, **hourly profile** (at which hours there is more activity), **activity per zone**,
**spatial distribution** (historical heatmap), **motion frequency**, **anomalies** (out-of-norm
peaks), **comparison with the previous period** (% change). **Esporta** (export) events, tracks
(per-second positions) and metrics (per minute) as CSV or JSON.

### 5.9 Analisi offline (offline analysis)

Drag a file or **Scegli file** (choose file), set the initial empty-room seconds (**Calibra sui
primi … s**, 0 = adaptive baseline), **Analizza dataset** (analyse). Results: duration, links,
events, tracks, activity over time, warnings. Downloadable sample datasets (JSON with nodes, CSV),
list of recent analyses.

### 5.10 Sistema & API (system and API)

Server state (mode, data, storage, uptime, processing cycle, connected clients, UDP port, packets
received/discarded), pipeline diagram, **ML classifier** (samples collected, accuracy, feature
importance, **Addestra** (train) / **Reset**) and links to Swagger UI, ReDoc, OpenAPI.

---

## 6. LIVE setup — Config A (existing Wi-Fi)

Uses the Wi-Fi card of the PC running the server (Windows: `netsh wlan`; Linux: `nmcli`).

1. Start the server on a PC **with Wi-Fi enabled**, located in the space to monitor.
2. At the top: **LIVE** and **CFG A**.
3. **Rete di sensing → Ricerca dispositivi**: the visible APs appear (network name, dBm). The PC
   node (receiver) is created automatically.
4. For each AP to use: enter X/Y/Z (metres) and **Registra**. 1–3 APs with a stable signal are
   enough (better than −70 dBm).
5. Optional: set the floor plan (§8).
6. Leave the space and press **Avvia calibrazione** (15–30 s).
7. The control centre shows changes and presence. Localisation is deliberately disabled: RSSI at
   1 Hz from a few APs does not carry enough spatial information.

## 7. LIVE setup — Config B (ESP32 network)

### 7.1 Hardware and placement

- 4–8 ESP32 boards (more nodes = more links = better position; 8 nodes ≈ 28 paths). ESP32,
  ESP32-S3, ESP32-C3/C6 with CSI support in ESP-IDF all work.
- USB power (a phone charger is enough).
- Nodes **along the perimeter**, on different sides, at a similar height (0.8–1.5 m), so that the
  links between pairs of nodes **cross** the zones to monitor. Avoid nodes in a row or all close
  together. Typical spacing 3–10 m.
- Server and nodes on the same 2.4 GHz Wi-Fi network. The server PC needs a **static IP** (or a
  DHCP reservation on the router), because it is written into the firmware.
- Windows Firewall: allow inbound Python on **UDP 5500** (data) and **UDP 5501** (control), private
  network.

### 7.2 Firmware (`firmware/esp32_csi`)

Requires **ESP-IDF ≥ 5.0** (on Windows: "ESP-IDF Tools Installer").

```powershell
cd firmware\esp32_csi
idf.py set-target esp32          # or esp32s3 / esp32c3 / esp32c6
idf.py menuconfig                # "WMI CSI node" menu
idf.py -p COM5 build flash monitor
```

| Option (*WMI CSI node* menu) | Meaning |
|---|---|
| `WMI_WIFI_SSID` / `WMI_WIFI_PASS` | Wi-Fi network (2.4 GHz) |
| `WMI_SERVER_IP` | IP of the PC running the server |
| `WMI_NODE_ID` | unique name (`ESP-01`, `ESP-02`, …): **different for every board** |
| `WMI_FORWARD_ALL` | debug: forward CSI from any transmitter (default no) |

Repeat for each board, changing `WMI_NODE_ID`. The node connects to Wi-Fi, sends UDP broadcast
beacons at 50 Hz (`wmi:<mac>`), receives the CSI of frames from the router and the other nodes
(recognised from their beacons), sends it to the server with its own MAC on UDP 5500, and answers
`discover`/`sync` on UDP 5501. CSI from unrelated devices is discarded on the node.

> The firmware follows the ESP-IDF 5 API but **has not been compiled or tested on real boards**
> in this environment: small adjustments may be needed on first build.

### 7.3 Configuration in the dashboard

1. Start the server, then power the nodes. At the top: **LIVE** and **CFG B**.
2. **Rete di sensing → Ricerca dispositivi**: `ESP-xx` nodes and the router (`TX-xxxx`) appear.
3. Measure each node's position in metres from the **top-left corner** of the floor plan (X to the
   right, Y downwards, Z = height). Enter it and **Registra** with role **TX+RX** for the ESP32 boards
   and **TX** for the router.
4. Check: state *online*, sampling ~50 Hz, CSI *attivo* (active).
5. **Signal quality test** on a few nodes: loss < 10 % and SNR > 15 dB = excellent. If poor: move the
   nodes closer or higher, away from metal/appliances, or change the router's Wi-Fi channel.
6. **Floor plan**: §8.
7. **Calibration**: everyone out, doors in their usual position, **Avvia calibrazione** (15–30 s).
   Repeat it after moving nodes or furniture, or if ghost tracks appear.
8. Go back in: the control centre, 2D map and tracking show tracks, zones and activity.

## 8. The floor plan: where it comes from and how to write it

The floor plan (size, named rooms, walls, doors) is **not detected by Wi-Fi**: you enter it. In DEMO
it is the one of the simulated apartment (14 × 9 m: Ingresso, Disimpegno, Soggiorno, Camera, Cucina,
Ufficio — entrance, hallway, living room, bedroom, kitchen, office). In LIVE, until you set it, it is a
**10 × 8 m placeholder rectangle** ("Ambiente live (da configurare)") and the dashboard says so.
It is saved in `backend/data/floorplan_live.json`.

How to write it (**Rete di sensing → Planimetria ambiente live (JSON)** → **Salva planimetria**):

1. Choose the origin: the top-left corner of the home. X to the right, Y downwards, metres.
2. Each room is a rectangle `{id, name, x, y, w, h}` (x, y = top-left corner; w, h = width and
   height). L-shaped rooms: two rectangles with the same name.
3. Each door is `[x, y, width]`: the door centre on the edge between two rooms (or on the perimeter).
4. **Walls** are computed automatically from the room edges, leaving the door gaps. They can also be
   given explicitly: `"walls": [[x1, y1, x2, y2], ...]`.

```json
{"name": "Home", "width": 14, "height": 9,
 "rooms": [{"id": "living", "name": "Living room", "x": 0, "y": 0, "w": 8, "h": 9},
           {"id": "bed",    "name": "Bedroom",     "x": 8, "y": 0, "w": 6, "h": 9}],
 "doors": [[8, 4.5, 0.9], [4, 9, 1.0]]}
```

Here the vertical wall at x = 8 separates the two rooms, with a 0.9 m door centred at y = 4.5, and the
entrance is on the bottom side at x = 4. Node coordinates must lie within `width` × `height`.

## 9. Trying LIVE without hardware (emulator)

`tools/esp32_emulator.py` sends the server UDP packets **identical to the firmware's** (router + 7
ESP32 boards in a 14 × 9 m apartment with walls and simulated people): it exercises the whole LIVE chain.

```powershell
backend\.venv\Scripts\python tools\esp32_emulator.py --minutes 10 --empty 60
```

It prints the nodes and their coordinates and writes the floor plan to
`tools/emulator_floorplan.json`. Then follow §7.3 (LIVE + CFG B, Ricerca dispositivi, register with
the printed coordinates, paste the floor plan, calibrate **within the first 60 s** while the emulated
room is empty). Options: `--host`, `--port`, `--seed`, `--truth file.json` (true positions, to
compare with `GET /api/tracks`). Received data is labelled `live`: delete it after testing (§18).

## 10. Offline analysis of recorded files

1. At the top **ANALYSIS** (or the **Analisi offline** page).
2. Drag a `.json`, `.csv`, `.txt` or `.log` file (formats in §15).
3. Set how many initial seconds are empty room (0 = adaptive baseline) and **Analizza dataset**.
4. The file is replayed in virtual time through the same pipeline as real time. Without node
   coordinates localisation is not reliable, and the UI says so.

## 11. Environment reconstruction (experimental)

An attempt to infer the floor plan from the data (page "Ricostruzione ambiente",
`GET /api/mapping/estimate`).

1. **Accumulated trajectories** (only real system estimates): travelled space is free space. A line
   approached from both sides but almost never crossed is a wall; where crossings concentrate there
   is a door; rooms are free space separated by walls and doors.
2. **Radio check**: from the empty-room RSSI, the attenuation per wall is estimated by regression
   (log-distance model + loss per crossed wall). 2–12 dB = walls confirmed; ~0 dB = hypotheses not
   supported.

Validation outcome: with precise tracks (0.45 m error) wall, door and rooms are recovered (5/5);
without walls no false wall appears. At the current accuracy (~1.2 m) walls are **not** recovered and
spurious hypotheses are rejected by the radio check: the interface says so and disables "Usa come
planimetria". It needs more precise localisation (more nodes, more bandwidth/antennas) and hours of
data. Room names cannot be inferred (rooms are numbered).

## 12. Measured performance

On simulation (to be re-measured on real hardware):

| Scenario | Result |
|---|---|
| DEMO, Config B, 2 people | median position error ~1.0–1.3 m, p90 ~2 m |
| LIVE with ESP32 emulator (8 nodes, 49 links, ~700k packets) | median 1.18–1.22 m, p90 2.2–2.35 m, 0.5–0.8 ghost tracks per cycle, 0 discarded packets, 0 tracks outside the floor plan, quality 93–94/100, cycle ~110 ms |
| People standing still for long | often not detected (physical limit of passive sensing) |
| LIVE Config A on real Wi-Fi | 3 APs detected, real RSSI, 0.5–1 Hz, change detection; localisation disabled |

## 13. Requirements and manual installation

| Component | Version | Notes |
|---|---|---|
| Windows 10/11 | — | Linux/macOS work with the manual commands; Config A uses `netsh` (Windows) or `nmcli` (Linux) |
| Python | ≥ 3.9 (tested 3.9.13) | "Add Python to PATH" during installation |
| Node.js | ≥ 20 | only to build the interface |
| Browser | recent Chrome/Edge/Firefox | WebGL for the 3D view |
| Optional | Docker, PostgreSQL+TimescaleDB, ESP-IDF ≥ 5, PyTorch | see the dedicated sections |

Backend (terminal 1):

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Frontend in development with live reload (terminal 2):

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 (the dev server proxies `/api` and `/ws` to the backend). Production with a
single process: `npm run build` in `frontend/`, then the backend alone, which serves `frontend/dist`
at http://localhost:8000. For access from other PCs: `--host 0.0.0.0` and open the port in the firewall.

Docker (TimescaleDB + backend with the built interface): `docker compose up --build`.

## 14. API

Interactive documentation: http://localhost:8000/docs (Swagger) and `/redoc`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/system` | state, mode, capabilities |
| POST | `/api/system/mode` | `{mode: demo\|live\|analysis, config: A\|B}` |
| GET | `/api/snapshot` | full real-time state |
| GET | `/api/tracks`, `/api/tracks/{id}` | active tracks / detail |
| GET | `/api/links`, `/api/events` | links, events |
| GET/POST | `/api/nodes` | list / register node |
| PUT/DELETE | `/api/nodes/{id}` | update / remove |
| POST | `/api/nodes/discover`, `/api/nodes/sync`, `/api/nodes/{id}/test` | discovery, synchronisation, signal test |
| POST/GET | `/api/calibration/start`, `/api/calibration` | `{duration_s}` / state |
| GET/PUT | `/api/floorplan` | floor plan (rooms, walls, doors) |
| GET | `/api/mapping/estimate?source=&hours=` | environment reconstruction |
| GET | `/api/analytics/{history,hourly,spatial,frequency,anomalies,compare}` | history |
| GET | `/api/export?kind=events\|tracks\|metrics&format=csv\|json&source=&hours=` | export |
| POST/GET | `/api/analysis/upload`, `/api/analysis/sample`, `/api/analysis/{id}` | offline analysis |
| POST | `/api/ml/classifier/train`, `/api/ml/classifier/reset` | classifier |
| WS | `/ws/live` | snapshots ~5 Hz; client message `{"type":"select_link","link":"A\|B"}` |

## 15. Data formats

**UDP from the nodes (port 5500)**, one JSON per packet:

```json
{"node":"ESP-01","mac":"24:6f:28:00:00:01","tx":"24:6f:28:00:00:03","ts":1734350000.12,"rssi":-52,"csi":[i0,r0,i1,r1,...]}
```

`csi` = 128 int8 values (64 subcarriers, imaginary/real pairs as provided by ESP-IDF).
`CSI_DATA,...` lines from the esp-csi project are also accepted. Control on UDP 5501:
`{"cmd":"discover"}`, `{"cmd":"sync","server_time":...}`.

**Files for analysis**:
- JSON: `{"nodes":[{id,x,y,z,role}], "floorplan":{...}?, "frames":[{"t", "link"|("tx","rx"), "rssi", "csi"}]}`
- CSV: `timestamp,link_id` (or `tx,rx`)`,rssi,` then `amp_*`/`phase_*` or `csi`
- esp-csi log (`CSI_DATA,...`)

## 16. Database and environment variables

Default **SQLite** in `backend/data/wmi.db` (no installation). For **PostgreSQL + TimescaleDB**:
`pip install "psycopg[binary]"` and `WMI_DATABASE_URL=postgresql://user:password@host/db`
(schema in `backend/db/init.sql`, hypertable on the `time` column). Every row has `source` =
`demo | live | analysis`.

Other files in `backend/data/`: `nodes_live_A.json` / `nodes_live_B.json` (nodes registered in LIVE),
`floorplan_live.json` (LIVE floor plan). A trained classifier stays in memory until restart.

| Variable | Default | Meaning |
|---|---|---|
| `WMI_MODE` | `demo` | mode at startup |
| `WMI_CONFIG` | `B` | configuration at startup |
| `WMI_TICK_S` | `0.2` | processing cycle period (s) |
| `WMI_DATABASE_URL` | local SQLite | database |
| `WMI_UDP_PORT` / `WMI_UDP_HOST` | `5500` / `0.0.0.0` | ESP32 packet reception |
| `WMI_HOST_RSSI_SCAN` | `1` | Config A: scan the PC's Wi-Fi |
| `WMI_HOST_RSSI_INTERVAL_S` | `2.0` | scan interval (s) |
| `WMI_DEMO_HISTORY_DAYS` | `14` | days of simulated history generated |
| `WMI_SEED` | `7` | simulator seed |
| `WMI_CORS_ORIGINS` | `*` | allowed origins |

## 17. Tests

```powershell
cd backend
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
cd ..\frontend
npx tsc -b        # type check
npm run build     # build
```

19 tests: DSP, detection, fusion (including reciprocal links), tracking (including floor-plan
bounds), simulator (walls, doors), environment reconstruction, offline analysis, API.

## 18. Troubleshooting

| Problem | Solution |
|---|---|
| `AVVIA.bat` closes immediately / "Python non trovato" (Python not found) | install Python with "Add to PATH", reopen |
| "running scripts is disabled" | use `AVVIA.bat` (bypass applies to that script only) |
| Blank page on :8000 | interface not built: `.\scripts\avvia.ps1 -Rebuild` |
| Port 8000 in use | `.\scripts\avvia.ps1 -Port 8080` |
| State "nessun dato" (no data) in LIVE B | nodes off, firewall UDP 5500/5501, wrong server IP in the firmware, nodes on another network; check `idf.py monitor` |
| Nodes online but low quality | look at the "Componenti qualità" (quality components) bars: calibrate, fix coordinates, add nodes on different sides |
| Many ghost tracks | calibration done with people present or furniture moved: repeat it |
| The map is not my home | the floor plan must be entered by hand (§8) |
| Config A: no networks | PC Wi-Fi off; on Windows the WLAN AutoConfig service is required |
| Empty 3D view | browser without WebGL / hardware acceleration disabled |
| Delete LIVE test data | stop the server; delete `backend/data/nodes_live_*.json` and `floorplan_live.json`; for history delete `backend/data/wmi.db*` (this also loses the DEMO history, which is regenerated) |

## 19. Stated limitations

- Localisation is probabilistic (confidence map + uncertainty radius).
- Entities close together (< ~1.5 m) may merge; the count is an estimate.
- People who stay still for a long time may not be detected.
- No identification of people: not supported by the data and not implemented.
- Config A (RSSI only) does not localise.
- The floor plan is not detected: it must be entered; automatic reconstruction needs higher accuracy (§11).
- ESP32 firmware and the PostgreSQL/TimescaleDB path are written but not verified on real
  hardware/databases; performance on real hardware must be measured.

## 20. Project structure

```
AVVIA.bat                 double-click start
scripts/avvia.ps1         installation + start
backend/
  app/main.py             REST API + WebSocket, serves the built interface
  app/manager.py          mode/source switching, storage
  app/engine/             pipeline: dsp, link_processor, fusion, tracking, classification, mapping, core
  app/sources/            simulator (DEMO), live (ESP32 UDP + host RSSI), csi_parse
  app/analysis.py         offline analysis (replay)
  app/analytics.py        historical statistics and export
  app/backfill.py         simulated DEMO history
  app/domain.py           nodes, floor plan, walls, geometry
  app/storage.py          SQLite / PostgreSQL
  app/ml/                 optional PyTorch model (CNN+GRU)
  tests/                  pytest
  data/                   database and LIVE configuration (generated)
frontend/src/
  App.tsx                 layout, navigation, mode selector
  pages/                  one page per menu entry
  components/             FloorMap (2D map), charts, ui (panels, toggles, tooltips)
  lib/                    API, WebSocket, types
firmware/esp32_csi/       ESP32 node firmware (ESP-IDF)
tools/esp32_emulator.py   ESP32 network emulator to try LIVE without hardware
Dockerfile, docker-compose.yml
```
