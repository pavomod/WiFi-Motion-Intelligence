# Wi-Fi Motion Intelligence Dashboard

Dashboard web per rilevare **presenza, movimento, direzione, velocità relativa, numero di entità e
zone di attività** in un ambiente usando solo le variazioni del segnale Wi-Fi (**CSI** e **RSSI**).

- Nessuna telecamera, microfono o GPS.
- Le persone sono **tracce anonime e temporanee** (`T-0007`): mai associate a identità.
- Ogni posizione è una **stima probabilistica** con la sua incertezza, mai un punto "esatto".
- Tre modalità: **DEMO** (simulazione realistica, nessun hardware), **LIVE** (hardware reale),
  **ANALYSIS** (file registrati).

---

## Indice

1. [Avvio rapido](#1-avvio-rapido)
2. [Come funziona, in parole semplici](#2-come-funziona-in-parole-semplici)
3. [Come funziona, spiegazione tecnica](#3-come-funziona-spiegazione-tecnica)
4. [Modalità e configurazioni](#4-modalità-e-configurazioni)
5. [La dashboard pagina per pagina](#5-la-dashboard-pagina-per-pagina)
6. [Configurazione LIVE — Config A (Wi-Fi esistente)](#6-configurazione-live--config-a-wi-fi-esistente)
7. [Configurazione LIVE — Config B (rete ESP32)](#7-configurazione-live--config-b-rete-esp32)
8. [La planimetria: da dove viene e come si scrive](#8-la-planimetria-da-dove-viene-e-come-si-scrive)
9. [Provare LIVE senza hardware (emulatore)](#9-provare-live-senza-hardware-emulatore)
10. [Analisi offline di file registrati](#10-analisi-offline-di-file-registrati)
11. [Ricostruzione ambiente (sperimentale)](#11-ricostruzione-ambiente-sperimentale)
12. [Prestazioni misurate](#12-prestazioni-misurate)
13. [Requisiti e installazione manuale](#13-requisiti-e-installazione-manuale)
14. [API](#14-api)
15. [Formati dati](#15-formati-dati)
16. [Database e variabili d'ambiente](#16-database-e-variabili-dambiente)
17. [Test](#17-test)
18. [Risoluzione problemi](#18-risoluzione-problemi)
19. [Limiti dichiarati](#19-limiti-dichiarati)
20. [Struttura del progetto](#20-struttura-del-progetto)

---

## 1. Avvio rapido

**Doppio clic su `AVVIA.bat`** nella cartella del progetto.

Alla prima esecuzione crea l'ambiente Python, installa le dipendenze e compila l'interfaccia
(qualche minuto, serve Internet). Poi avvia il server e apre il browser su
**http://localhost:8000**. Per fermare: `Ctrl+C` nella finestra nera, oppure chiuderla.

Il sistema parte in **DEMO**: dati simulati, subito utilizzabile senza hardware.

Da PowerShell, equivalente:

```powershell
.\scripts\avvia.ps1             # avvio normale
.\scripts\avvia.ps1 -Rebuild    # ricompila l'interfaccia (dopo modifiche al frontend)
.\scripts\avvia.ps1 -Port 8080  # porta diversa
```

Requisiti minimi: Windows 10/11, **Python 3.9+** (con "Add to PATH"), **Node.js 20+**. Dettagli in §13.

Ogni pulsante, interruttore e campo dell'interfaccia mostra una **spiegazione al passaggio del mouse**.

---

## 2. Come funziona, in parole semplici

**L'idea.** Il Wi-Fi riempie la casa di onde radio. Tra un trasmettitore (router o scheda ESP32) e un
ricevitore le onde arrivano sia in linea retta sia rimbalzando su pareti, mobili e persone. Il corpo
umano è fatto in gran parte d'acqua e **assorbe e riflette** le onde: quando una persona si muove, il
segnale che arriva al ricevitore cambia in modo misurabile. Il sistema non "vede" le persone: misura
**quanto e dove** il segnale viene disturbato.

**Un'analogia.** Immagina la stanza attraversata da tanti fili invisibili tesi tra coppie di
dispositivi (i **link**). Una persona che passa "pizzica" i fili vicini. Se si sa dove sono i fili e
quali vibrano, si capisce più o meno dove si trova la persona: dove si incrociano i fili che vibrano.

**Cosa serve per funzionare bene.**
1. **Calibrazione**: prima si registra come si comporta il segnale con la stanza **vuota**. È il
   riferimento: tutto ciò che si discosta è movimento.
2. **Tanti link incrociati**: con un solo link si sa *che* qualcuno si muove, non *dove*. Con 6–8
   dispositivi sui lati dell'ambiente i link si incrociano e la posizione diventa stimabile.
3. **Posizione dei dispositivi**: il sistema deve sapere dove sono i nodi (coordinate in metri).
4. **Planimetria**: stanze, pareti e porte **le scrivi tu** (il Wi-Fi non le misura); servono per
   dare un nome alle zone ("Soggiorno") e disegnare la mappa.

**Cosa ottieni.**
- *Presenza / movimento*: sì, anche con il solo Wi-Fi di casa (Config A).
- *Posizione approssimata* (errore tipico ~1 m), *direzione*, *velocità relativa*, *numero
  stimato di persone*, *zone più frequentate*: con la rete di ESP32 (Config B).
- *Chi è la persona*: **no**, e non viene mai tentato.
- *Persona immobile a lungo*: spesso non rilevata (non disturba il segnale).

**Cosa vedi sullo schermo.** Una mappa con i dispositivi (rombi), le linee dei link (si illuminano
quando disturbate), una "nuvola" colorata dove è probabile che ci sia qualcuno, e un pallino per ogni
persona stimata con un'ellisse attorno: l'ellisse dice *"è qui dentro con buona probabilità"*.

---

## 3. Come funziona, spiegazione tecnica

### 3.1 Segnali

- **RSSI** (Received Signal Strength Indicator): potenza totale ricevuta in dBm, un numero per pacchetto.
  Grossolano: risente di persone vicine al cammino diretto, ma è rumoroso e in Config A arriva a 0,5–1 Hz.
- **CSI** (Channel State Information): per ogni pacchetto OFDM, la risposta complessa del canale
  H(f) su ciascuna sottoportante (64 bin a 20 MHz, 52 utili). Ampiezza e fase per frequenza descrivono il
  multipath: un corpo che si sposta cambia lunghezze e attenuazioni dei cammini, quindi |H(f)| e ∠H(f).
  Gli ESP32 la forniscono via `esp_wifi_set_csi_rx_cb` a ~50 Hz per link.

### 3.2 Pipeline (codice in `backend/app/engine`, ciclo ogni 200 ms)

1. **Acquisizione** (`sources/`, `analysis.py`): simulatore (DEMO), UDP ESP32 / scansione RSSI del PC
   (LIVE), replay di file (ANALYSIS). Ogni link `TX→RX` ha un buffer temporale.
2. **Sanificazione CSI** (`dsp.py`):
   - fase: unwrap lungo le sottoportanti + rimozione del trend lineare (elimina CFO/STO, cioè gli
     offset di frequenza e tempo tra le radio, che altrimenti rendono la fase casuale);
   - ampiezza: normalizzazione per pacchetto (compensa l'AGC, il controllo automatico del guadagno);
   - filtro **Hampel** (mediana mobile, soglia 3σ) contro outlier/pacchetti corrotti;
   - **Butterworth** passa-basso a fase zero (`sosfiltfilt`) per tenere la banda del movimento umano.
3. **Feature per link** (`link_processor.py`, finestra 2 s con CSI, 8 s con solo RSSI):
   - **PCA** sulla matrice tempo × sottoportanti (autovettori della covarianza): la prima componente
     concentra la variazione dovuta al movimento e rigetta il rumore indipendente per sottoportante;
   - **Doppler**: spettro della componente principale → frequenza dominante f → velocità *relativa*
     v ≈ f·λ/2 (λ ≈ 12,5 cm a 2,4 GHz). È la velocità di variazione della lunghezza del cammino, non la
     velocità vera della persona;
   - varianza d'ampiezza, deviazione RSSI, SNR stimato.
4. **Rilevamento** per link: **z-score robusto** z = (x − mediana_baseline) / (1,4826·MAD_baseline)
   rispetto alla baseline a stanza vuota. Isteresi: il link diventa *attivo* sopra z = 4 e torna
   *inattivo* sotto 2,5 (niente sfarfallii). Senza calibrazione si usa una baseline adattiva (meno affidabile).
5. **Fusione spaziale** (`fusion.py`), una sorta di tomografia radio (RTI):
   - griglia della planimetria a 0,25 m; per ogni cella e ogni link un **peso di sensibilità**:
     forte dentro l'ellisse di Fresnel del cammino diretto (ombra, decadimento e^(−eccesso/0,25 m)),
     più debole per lo scattering (decadimento e^(−eccesso/1,5 m)), dove *eccesso* = d(TX,p)+d(p,RX)−d(TX,RX);
   - i link reciproci A→B e B→A sono lo **stesso cammino fisico**: vengono mediati e contati una volta;
   - immagine = filtro adattato dei pesi con gli z dei cammini; più persone estratte con **matching
     pursuit** (si prende il picco, si sottrae il suo contributo, si ripete, max 4);
   - un picco è accettato solo se supportato da **≥ 2 cammini** concordi; la covarianza della posizione
     deriva dalla forma del picco (+0,35 m di incertezza minima); eventi su un link isolato = *transitori*.
6. **Tracking** (`tracking.py`): filtro di **Kalman** a velocità costante (stato x, y, vx, vy),
   associazione misure-tracce con algoritmo **ungherese** e gate di Mahalanobis (χ² = 9,21, 99 %),
   conferma M-di-N (traccia confermata dopo 3 rilevamenti), *coasting* (una traccia non rilevata
   rallenta e resta per un po'), velocità massima 2,5 m/s, posizione limitata alla planimetria,
   **ID temporanei** che non vengono mai riutilizzati per la stessa persona.
7. **Classificazione** (`classification.py`): regole su velocità e Doppler → *presenza statica*
   (< 0,2 m/s), *camminata* (< 1,6 m/s), *movimento rapido*. Facoltativo un **RandomForest** sulle
   feature (velocità, Doppler, z medio, supporto, incertezza, intensità) con soglia di probabilità 0,7:
   sotto soglia la categoria è *non determinata*. Modello CNN+GRU PyTorch opzionale in `app/ml/`.
8. **Qualità** (0–100): media pesata di nodi online, link attivi, SNR, campionamento (pacchetti/s
   rispetto al nominale), calibrazione, capacità hardware (CSI sì/no), geometria (quanto i link si
   incrociano). Ogni posizione riporta il raggio d'incertezza (2σ).
9. **Eventi e archiviazione**: nuove tracce, cambi zona, fine traccia, anomalie, calibrazione, nodi;
   archiviati con metriche al minuto e posizioni al secondo (`source` = demo/live/analysis).
10. **Distribuzione**: snapshot JSON via WebSocket `/ws/live` ~5 volte al secondo all'interfaccia.

### 3.3 Architettura

```
 ESP32 / router ──UDP 5500──┐
 scheda Wi-Fi PC (netsh) ───┼─► sources ─► link_processor ─► fusion ─► tracking ─► classification
 simulatore (DEMO) ─────────┤                                                            │
 file (ANALYSIS) ───────────┘                     storage (SQLite/Timescale) ◄──────────┤
                                                   REST /api/*  +  WebSocket /ws/live ◄──┘
                                                              │
                                    React + Tailwind + Recharts + Three.js (browser)
```

Backend: Python, FastAPI, NumPy/SciPy, scikit-learn. Frontend: React + TypeScript, Tailwind,
Recharts (grafici), Canvas 2D (mappa), Three.js (3D). Firmware: C, ESP-IDF 5.

---

## 4. Modalità e configurazioni

Si scelgono in alto a destra (`DEMO / LIVE / ANALYSIS` e `CFG A / CFG B`). Il cambio è immediato.

| Modalità | Sorgente | Etichetta dati |
|---|---|---|
| **DEMO** | simulatore fisico: multipath, blocco del cammino diretto, riflessioni, pareti (4,5 dB), micro-movimenti, errori hardware (CFO/STO/AGC), perdita pacchetti, interferenze; persone che si spostano tra le stanze passando dalle porte | badge **DATI SIMULATI**; al primo avvio genera 14 giorni di storico simulato |
| **LIVE** | hardware reale | badge **DATI REALI** |
| **ANALYSIS** | file caricato | badge **DATASET OFFLINE** |

I dati delle tre origini sono sempre separati (archivio, grafici, export).

| | Config A — Wi-Fi esistente | Config B — rete ESP32 dedicata |
|---|---|---|
| Hardware | router/AP già presenti + scheda Wi-Fi del PC | 4–8+ ESP32 con firmware fornito (+ router) |
| Dato | solo RSSI degli AP visibili, 0,5–1 Hz | CSI 52 sottoportanti + RSSI, ~50 Hz per link |
| Rileva | presenza/variazioni marcate | presenza, movimento, direzione, velocità relativa, conteggio, zone |
| Localizza | **no** (dichiarato in UI) | sì, probabilistica, con ≥ 3 link incrociati |

---

## 5. La dashboard pagina per pagina

### 5.1 Elementi sempre visibili

- **Menu a sinistra**: le pagine. Il logo in alto comprime/espande il menu.
- **Barra in alto**: nome pagina · **stato** · **origine dati** · messaggio di stato · selettori
  modalità e configurazione · icona connessione con **tempo di ciclo** (ms di elaborazione) · ora.
- **Stato**: *operativo* (tutto regolare), *degradato* (funziona ma con limiti: non calibrato, nodi
  offline, pochi link), *calibrazione* (baseline in corso), *nessun dato* (nessun pacchetto recente:
  nodi spenti o rete/firewall), *analisi offline*.
- **Banner**: durante la calibrazione (barra di avanzamento); in LIVE, l'origine della planimetria
  (inserita a mano, oppure segnaposto da configurare).

### 5.2 Centro di controllo

**Indicatori (riga in alto)**

| Indicatore | Significato |
|---|---|
| Access point attivi | trasmettitori online (TX o TX+RX) · nodi online / totali · link in acquisizione |
| Entità rilevate | tracce confermate ora, con intervallo di stima (min–max) |
| Eventi movimento / min | eventi negli ultimi 60 s |
| Intensità variazioni | z medio dei link (0–2 calmo, > 3 movimento marcato, arancione) |
| Qualità rilevamento | indice 0–100 (vedi §3.2 punto 8) |
| Ultimo evento | tipo e quanto tempo fa |
| Stato sistema | come il badge in alto, con spiegazione |

**Mappa**: planimetria con stanze e pareti; rombi = nodi (quadrato = router/AP); linee = link
(tratteggiate e rosse se il nodo è offline, brillanti se perturbate); nuvola = probabilità di presenza;
pallini colorati = tracce con ID ed ellisse d'incertezza. Comandi: *Heatmap live* (probabilità
istantanea) / *Attività cumulata* (ultimi minuti) / *Off*; interruttori *Link*, *Copertura*,
*Ground truth* (solo DEMO: posizione vera delle persone simulate). Clic su una traccia = dettaglio.

**Pannello real-time**: modalità, sorgente dati (CSI+RSSI o solo RSSI), localizzazione (attiva / non
disponibile), link calibrati, **componenti della qualità** (barre verdi/gialle/rosse: indicano cosa
migliorare) e limiti della configurazione corrente.

**Tracce attive**: ID, zona, velocità, direzione (N, NE, E, … con N = alto della mappa), permanenza,
confidenza. Clic su una riga = evidenzia sulla mappa.

**Segnale del link**: grafico del link scelto dal menu a tendina (● = perturbato ora). Schede:
*RSSI* (dBm nel tempo), *Ampiezza CSI* (media e varianza), *Fase* (fase sanificata di 2
sottoportanti), *Sottoportanti* (profilo istantaneo sulle 52 sottoportanti).

**Attività nel tempo (2 min)**: intensità e numero di entità. **Variazioni per link**: barra z-score
per ciascun link (clic = mostra quel link). **Timeline eventi**: *Nuova traccia*, *Cambio zona*,
*Traccia terminata*, *Inizio/Fine attività*, *Anomalia* (variazione forte non spiegata da una traccia),
*Transitorio* (evento su un solo link, scartato come posizione), *Nodo* (online/offline), *Calibrazione*.

### 5.3 Mappa spaziale 2D

La mappa a tutto schermo con tutti i livelli attivabili:
*Planimetria e zone* (le stanze si colorano con l'attività), *Aree di copertura radio*,
*Collegamenti TX↔RX*, *Zone di sensibilità (ellissi di Fresnel)*, *Traiettorie* (scia recente),
*Ellissi di confidenza 2σ* (area con ~95 % di probabilità), *Ground truth* (DEMO).
A destra: **attività per zona** (% di tempo con presenza) e **dettaglio traccia** (clic su un
marker) o **segnale del link** (clic su un link). Passando il mouse sulla mappa compaiono coordinate
e informazioni dell'oggetto sotto il cursore.

### 5.4 Vista 3D

Stessa scena in 3D: pareti estruse, nodi all'altezza reale, link, tracce come colonne con scia,
heatmap sul pavimento. Mouse: trascina = ruota, rotella = zoom, tasto destro = sposta.
Interruttori: Link, Traiettorie, Heatmap.

### 5.5 Tracking entità

Tabella completa: ID temporaneo, stato (*in movimento* = rilevata ora, *posizione mantenuta* = non rilevata da poco, posizione prevista), posizione stimata
± incertezza, zona, direzione, velocità relativa, permanenza, attività, categoria ML, numero di link
di supporto, confidenza. Selezionando una traccia: **storico spostamenti** sulla planimetria e
**coordinate X/Y nel tempo**. Le tracce spariscono dopo un periodo senza rilevamenti; l'ID non viene
mai riassegnato.

### 5.6 Rete di sensing (configurazione)

- **Configurazioni A/B**: descrizione e quale è attiva.
- **Nodi registrati**: ID, tipo, ruolo (TX/RX/TX+RX), coordinate **X/Y/Z modificabili** (poi pulsante
  Salva), IP, stato (online/offline), RSSI, campionamento (Hz), CSI (attivo/inattivo/non supportato),
  ultima comunicazione, offset di clock. Azioni: **test qualità segnale**, **rimozione**.
  Avviso se un nodo è fuori dalla planimetria.
- **Posizionamento**: trascinare i nodi sulla mappa per spostarli (poi Salva nella tabella).
- **Ricerca dispositivi**: Config A = reti Wi-Fi visibili dal PC; Config B = nodi ESP32 che inviano
  pacchetti (e il router, riconosciuto dal MAC). **Sincronizza**: allinea gli orologi dei nodi.
- **Dispositivi scoperti**: per ognuno X/Y/Z, ruolo e **Registra**.
- **Registrazione manuale**: ID (per gli ESP32 = `WMI_NODE_ID` del firmware), tipo, ruolo, IP, X/Y/Z.
- **Test qualità segnale**: per ogni link del nodo pacchetti/s, perdita %, RSSI medio ± deviazione,
  SNR, con giudizio (*ottimo* / *sufficiente* / *scarso*) e consigli.
- **Calibrazione**: durata (3–120 s) e **Avvia calibrazione** (stanza vuota!); link calibrati x/y.
- **Planimetria ambiente live (JSON)**: editor della planimetria (§8), solo in LIVE.

### 5.7 Ricostruzione ambiente

Stima sperimentale di pareti/porte/ambienti dalle traiettorie (§11). Periodo (1 h, 6 h, 24 h, 7 g),
**Ricalcola**, livelli (spazio frequentato, ambienti stimati, planimetria attuale, nodi), pannello
**Esito** con qualità, verdetto, verifica radio e (in DEMO) confronto con la planimetria vera.
**Usa come planimetria** è abilitato solo in LIVE e solo se la stima è affidabile.

### 5.8 Analytics & storico

Scelta **origine** (Demo/Live) e **periodo** (24 h, 7 g, 30 g). Grafici: andamento di eventi ed
entità, **profilo orario** (a che ore c'è più attività), **attività per zona**, **distribuzione
spaziale** (mappa di calore storica), **frequenza dei movimenti**, **anomalie** (picchi fuori norma),
**confronto con il periodo precedente** (variazione %). **Esporta** eventi, tracce (posizioni al
secondo) e metriche (al minuto) in CSV o JSON.

### 5.9 Analisi offline

Trascinare un file o **Scegli file**, impostare i secondi iniziali a stanza vuota (**Calibra sui
primi … s**, 0 = baseline adattiva), **Analizza dataset**. Risultati: durata, link, eventi, tracce,
attività nel tempo, avvisi. Dataset di esempio scaricabili (JSON con nodi, CSV), elenco analisi recenti.

### 5.10 Sistema & API

Stato del server (modalità, dati, storage, uptime, ciclo di elaborazione, client collegati, porta UDP,
pacchetti ricevuti/scartati), schema della pipeline, **classificatore ML** (campioni raccolti,
accuratezza, importanza delle feature, **Addestra** / **Reset**) e link a Swagger UI, ReDoc, OpenAPI.

---

## 6. Configurazione LIVE — Config A (Wi-Fi esistente)

Usa la scheda Wi-Fi del PC su cui gira il server (Windows: `netsh wlan`; Linux: `nmcli`).

1. Avviare il server su un PC **con Wi-Fi attivo**, posizionato nell'ambiente da monitorare.
2. In alto: **LIVE** e **CFG A**.
3. **Rete di sensing → Ricerca dispositivi**: compaiono gli AP visibili (nome rete, dBm). Il nodo
   del PC (ricevitore) viene creato automaticamente.
4. Per ogni AP da usare: inserire X/Y/Z (metri) e **Registra**. Bastano 1–3 AP con segnale stabile
   (meglio di −70 dBm).
5. Facoltativo: impostare la planimetria (§8).
6. Uscire dall'ambiente e **Avvia calibrazione** (15–30 s).
7. Il Centro di controllo mostra variazioni e presenza. La localizzazione è volutamente disattivata:
   l'RSSI a 1 Hz da pochi AP non contiene abbastanza informazione spaziale.

## 7. Configurazione LIVE — Config B (rete ESP32)

### 7.1 Hardware e disposizione

- 4–8 ESP32 (più nodi = più link = posizione migliore; 8 nodi ≈ 28 cammini). Vanno bene ESP32,
  ESP32-S3, ESP32-C3/C6 con supporto CSI in ESP-IDF.
- Alimentazione USB (un caricatore da telefono basta).
- Nodi **lungo il perimetro**, su lati diversi, ad altezza simile (0,8–1,5 m), così che i link tra
  coppie di nodi **attraversino** le zone da monitorare. Evitare nodi in fila o tutti vicini.
  Distanza tipica 3–10 m.
- Server e nodi sulla stessa rete Wi-Fi 2,4 GHz. Il PC server deve avere un **IP fisso** (o
  prenotazione DHCP sul router), perché è scritto nel firmware.
- Firewall di Windows: consentire Python in ingresso su **UDP 5500** (dati) e **UDP 5501** (controllo),
  rete privata.

### 7.2 Firmware (`firmware/esp32_csi`)

Richiede **ESP-IDF ≥ 5.0** (su Windows: "ESP-IDF Tools Installer").

```powershell
cd firmware\esp32_csi
idf.py set-target esp32          # oppure esp32s3 / esp32c3 / esp32c6
idf.py menuconfig                # menu "WMI CSI node"
idf.py -p COM5 build flash monitor
```

| Opzione (menu *WMI CSI node*) | Significato |
|---|---|
| `WMI_WIFI_SSID` / `WMI_WIFI_PASS` | rete Wi-Fi (2,4 GHz) |
| `WMI_SERVER_IP` | IP del PC con il server |
| `WMI_NODE_ID` | nome univoco (`ESP-01`, `ESP-02`, …): **diverso per ogni scheda** |
| `WMI_FORWARD_ALL` | debug: inoltra il CSI di qualsiasi trasmettitore (default no) |

Ripetere per ogni scheda cambiando `WMI_NODE_ID`. Il nodo si collega al Wi-Fi, trasmette beacon UDP
broadcast a 50 Hz (`wmi:<mac>`), riceve il CSI dei frame del router e degli altri nodi (riconosciuti
dai beacon), lo invia al server con il proprio MAC su UDP 5500, risponde a `discover`/`sync` su UDP 5501.
Il CSI di dispositivi estranei è scartato sul nodo.

> Il firmware segue le API ESP-IDF 5 ma **non è stato compilato né provato su schede reali** in
> questo ambiente: alla prima compilazione possono servire piccoli adattamenti.

### 7.3 Configurazione nella dashboard

1. Avviare il server, poi accendere i nodi. In alto: **LIVE** e **CFG B**.
2. **Rete di sensing → Ricerca dispositivi**: compaiono `ESP-xx` e il router (`TX-xxxx`).
3. Misurare la posizione di ogni nodo in metri dall'**angolo in alto a sinistra** della planimetria
   (X verso destra, Y verso il basso, Z = altezza). Inserirla e **Registra** con ruolo **TX+RX** per
   gli ESP32, **TX** per il router.
4. Controllare: stato *online*, campionamento ~50 Hz, CSI *attivo*.
5. **Test qualità** su qualche nodo: perdita < 10 % e SNR > 15 dB = ottimo. Se scarso: avvicinare o
   alzare i nodi, allontanarli da metallo/elettrodomestici, cambiare canale Wi-Fi del router.
6. **Planimetria**: §8.
7. **Calibrazione**: tutti fuori, porte nella posizione abituale, **Avvia calibrazione** (15–30 s).
   Ripeterla dopo aver spostato nodi o mobili, o se compaiono tracce fantasma.
8. Rientrare: Centro di controllo, Mappa 2D e Tracking mostrano tracce, zone e attività.

## 8. La planimetria: da dove viene e come si scrive

La planimetria (dimensioni, stanze con nomi, pareti, porte) **non viene rilevata dal Wi-Fi**: la
inserisci tu. In DEMO è quella dell'appartamento simulato (14 × 9 m: Ingresso, Disimpegno, Soggiorno,
Camera, Cucina, Ufficio). In LIVE, finché non la imposti, è un **rettangolo segnaposto 10 × 8 m**
("Ambiente live (da configurare)") e la dashboard lo segnala. Si salva in `backend/data/floorplan_live.json`.

Come scriverla (**Rete di sensing → Planimetria ambiente live (JSON)** → **Salva planimetria**):

1. Scegliere l'origine: angolo in alto a sinistra della casa. X verso destra, Y verso il basso, metri.
2. Ogni stanza è un rettangolo `{id, name, x, y, w, h}` (x, y = angolo in alto a sinistra; w, h =
   larghezza e altezza). Stanze a L: due rettangoli con lo stesso nome.
3. Ogni porta è `[x, y, larghezza]`: il centro della porta sul bordo tra due stanze (o sul perimetro).
4. Le **pareti** vengono calcolate automaticamente dai bordi delle stanze, lasciando i varchi delle
   porte. Si possono anche dare esplicitamente: `"walls": [[x1, y1, x2, y2], ...]`.

```json
{"name": "Casa", "width": 14, "height": 9,
 "rooms": [{"id": "sogg", "name": "Soggiorno", "x": 0, "y": 0, "w": 8, "h": 9},
           {"id": "cam",  "name": "Camera",    "x": 8, "y": 0, "w": 6, "h": 9}],
 "doors": [[8, 4.5, 0.9], [4, 9, 1.0]]}
```

Qui la parete verticale a x = 8 separa le due stanze, con una porta larga 0,9 m centrata a y = 4,5, e
l'ingresso è sul lato inferiore a x = 4. Le coordinate dei nodi devono stare dentro `width` × `height`.

## 9. Provare LIVE senza hardware (emulatore)

`tools/esp32_emulator.py` invia al server pacchetti UDP **identici a quelli del firmware** (router + 7
ESP32 in un appartamento 14 × 9 m con pareti e persone simulate): verifica tutta la catena LIVE.

```powershell
backend\.venv\Scripts\python tools\esp32_emulator.py --minutes 10 --empty 60
```

Stampa nodi e coordinate e scrive la planimetria in `tools/emulator_floorplan.json`. Poi seguire §7.3
(LIVE + CFG B, Ricerca dispositivi, registrare con le coordinate stampate, incollare la planimetria,
calibrare **entro i primi 60 s** mentre la stanza emulata è vuota). Opzioni: `--host`, `--port`,
`--seed`, `--truth file.json` (posizioni vere, da confrontare con `GET /api/tracks`).
I dati ricevuti risultano `live`: dopo le prove si possono eliminare (§18).

## 10. Analisi offline di file registrati

1. In alto **ANALYSIS** (o pagina **Analisi offline**).
2. Trascinare un file `.json`, `.csv`, `.txt` o `.log` (formati in §15).
3. Indicare quanti secondi iniziali sono a stanza vuota (0 = baseline adattiva) e **Analizza dataset**.
4. Il file è riprodotto in tempo virtuale nella stessa pipeline del tempo reale. Senza coordinate dei
   nodi la localizzazione non è attendibile e viene segnalato.

## 11. Ricostruzione ambiente (sperimentale)

Tentativo di dedurre la planimetria dai dati (pagina "Ricostruzione ambiente", `GET /api/mapping/estimate`).

1. **Traiettorie accumulate** (solo stime reali del sistema): lo spazio percorso è libero. Una linea
   avvicinata da entrambi i lati ma quasi mai attraversata è una parete; dove gli attraversamenti si
   concentrano c'è una porta; le stanze sono lo spazio libero separato da pareti e porte.
2. **Verifica radio**: dall'RSSI a stanza vuota si stima per regressione l'attenuazione per parete
   (modello log-distanza + perdita per parete attraversata). 2–12 dB = pareti confermate; ~0 dB =
   ipotesi non supportate.

Esito della validazione: con tracce precise (errore 0,45 m) parete, porta e stanze ritrovate (5/5);
senza pareti nessuna parete falsa. Con la precisione attuale (~1,2 m) le pareti **non** vengono
ritrovate e le ipotesi spurie sono bocciate dalla verifica radio: l'interfaccia lo dichiara e
disattiva "Usa come planimetria". Servono localizzazione più precisa (più nodi, più banda/antenne) e
ore di dati. I nomi degli ambienti non sono deducibili (vengono numerati).

## 12. Prestazioni misurate

Su simulazione (su hardware reale vanno rimisurate):

| Scenario | Risultato |
|---|---|
| DEMO, Config B, 2 persone | errore di posizione mediano ~1,0–1,3 m, p90 ~2 m |
| LIVE con emulatore ESP32 (8 nodi, 49 link, ~700 mila pacchetti) | mediana 1,18–1,22 m, p90 2,2–2,35 m, 0,5–0,8 tracce fantasma per ciclo, 0 pacchetti scartati, 0 tracce fuori planimetria, qualità 93–94/100, ciclo ~110 ms |
| Persone ferme a lungo | spesso non rilevate (limite fisico del sensing passivo) |
| LIVE Config A su Wi-Fi reale | 3 AP rilevati, RSSI reale, 0,5–1 Hz, rilevamento variazioni; localizzazione disattivata |

## 13. Requisiti e installazione manuale

| Componente | Versione | Note |
|---|---|---|
| Windows 10/11 | — | Linux/macOS funzionano con i comandi manuali; Config A usa `netsh` (Windows) o `nmcli` (Linux) |
| Python | ≥ 3.9 (testato 3.9.13) | "Add Python to PATH" durante l'installazione |
| Node.js | ≥ 20 | solo per compilare l'interfaccia |
| Browser | Chrome/Edge/Firefox recenti | WebGL per la vista 3D |
| Facoltativi | Docker, PostgreSQL+TimescaleDB, ESP-IDF ≥ 5, PyTorch | vedi sezioni dedicate |

Backend (terminale 1):

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Frontend in sviluppo con ricarica automatica (terminale 2):

```powershell
cd frontend
npm install
npm run dev
```

Aprire http://localhost:5173 (il dev server inoltra `/api` e `/ws` al backend). Produzione con un solo
processo: `npm run build` in `frontend/`, poi solo il backend, che serve `frontend/dist` su
http://localhost:8000. Per l'accesso da altri PC: `--host 0.0.0.0` e porta aperta nel firewall.

Docker (TimescaleDB + backend con interfaccia compilata): `docker compose up --build`.

## 14. API

Documentazione interattiva: http://localhost:8000/docs (Swagger) e `/redoc`.

| Metodo | Percorso | Funzione |
|---|---|---|
| GET | `/api/system` | stato, modalità, capacità |
| POST | `/api/system/mode` | `{mode: demo\|live\|analysis, config: A\|B}` |
| GET | `/api/snapshot` | stato real-time completo |
| GET | `/api/tracks`, `/api/tracks/{id}` | tracce attive / dettaglio |
| GET | `/api/links`, `/api/events` | link, eventi |
| GET/POST | `/api/nodes` | elenco / registrazione nodo |
| PUT/DELETE | `/api/nodes/{id}` | modifica / rimozione |
| POST | `/api/nodes/discover`, `/api/nodes/sync`, `/api/nodes/{id}/test` | ricerca, sincronizzazione, test segnale |
| POST/GET | `/api/calibration/start`, `/api/calibration` | `{duration_s}` / stato |
| GET/PUT | `/api/floorplan` | planimetria (stanze, pareti, porte) |
| GET | `/api/mapping/estimate?source=&hours=` | ricostruzione ambiente |
| GET | `/api/analytics/{history,hourly,spatial,frequency,anomalies,compare}` | storico |
| GET | `/api/export?kind=events\|tracks\|metrics&format=csv\|json&source=&hours=` | esportazione |
| POST/GET | `/api/analysis/upload`, `/api/analysis/sample`, `/api/analysis/{id}` | analisi offline |
| POST | `/api/ml/classifier/train`, `/api/ml/classifier/reset` | classificatore |
| WS | `/ws/live` | snapshot ~5 Hz; messaggio client `{"type":"select_link","link":"A\|B"}` |

## 15. Formati dati

**UDP dai nodi (porta 5500)**, un JSON per pacchetto:

```json
{"node":"ESP-01","mac":"24:6f:28:00:00:01","tx":"24:6f:28:00:00:03","ts":1734350000.12,"rssi":-52,"csi":[i0,r0,i1,r1,...]}
```

`csi` = 128 interi int8 (64 sottoportanti, coppie immaginario/reale come fornite da ESP-IDF).
Accettate anche le righe `CSI_DATA,...` del progetto esp-csi. Controllo su UDP 5501:
`{"cmd":"discover"}`, `{"cmd":"sync","server_time":...}`.

**File per l'analisi**:
- JSON: `{"nodes":[{id,x,y,z,role}], "floorplan":{...}?, "frames":[{"t", "link"|("tx","rx"), "rssi", "csi"}]}`
- CSV: `timestamp,link_id` (oppure `tx,rx`)`,rssi,` poi `amp_*`/`phase_*` oppure `csi`
- log esp-csi (`CSI_DATA,...`)

## 16. Database e variabili d'ambiente

Default **SQLite** in `backend/data/wmi.db` (nessuna installazione). Per **PostgreSQL + TimescaleDB**:
`pip install "psycopg[binary]"` e `WMI_DATABASE_URL=postgresql://utente:password@host/db`
(schema in `backend/db/init.sql`, hypertable sulla colonna `time`). Ogni riga ha `source` =
`demo | live | analysis`.

Altri file in `backend/data/`: `nodes_live_A.json` / `nodes_live_B.json` (nodi registrati in LIVE),
`floorplan_live.json` (planimetria LIVE). Il classificatore addestrato resta in memoria fino al riavvio.

| Variabile | Default | Significato |
|---|---|---|
| `WMI_MODE` | `demo` | modalità all'avvio |
| `WMI_CONFIG` | `B` | configurazione all'avvio |
| `WMI_TICK_S` | `0.2` | periodo del ciclo di elaborazione (s) |
| `WMI_DATABASE_URL` | SQLite locale | database |
| `WMI_UDP_PORT` / `WMI_UDP_HOST` | `5500` / `0.0.0.0` | ricezione pacchetti ESP32 |
| `WMI_HOST_RSSI_SCAN` | `1` | Config A: scansione Wi-Fi del PC |
| `WMI_HOST_RSSI_INTERVAL_S` | `2.0` | intervallo scansione (s) |
| `WMI_DEMO_HISTORY_DAYS` | `14` | giorni di storico simulato generati |
| `WMI_SEED` | `7` | seme del simulatore |
| `WMI_CORS_ORIGINS` | `*` | origini consentite |

## 17. Test

```powershell
cd backend
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
cd ..\frontend
npx tsc -b        # controllo tipi
npm run build     # compilazione
```

19 test: DSP, rilevamento, fusione (inclusi link reciproci), tracking (inclusi limiti della
planimetria), simulatore (pareti, porte), ricostruzione ambiente, analisi offline, API.

## 18. Risoluzione problemi

| Problema | Soluzione |
|---|---|
| `AVVIA.bat` si chiude subito / "Python non trovato" | installare Python con "Add to PATH", riaprire |
| "esecuzione di script disabilitata" | usare `AVVIA.bat` (bypass solo per lo script) |
| Pagina bianca su :8000 | interfaccia non compilata: `.\scripts\avvia.ps1 -Rebuild` |
| Porta 8000 occupata | `.\scripts\avvia.ps1 -Port 8080` |
| Stato "nessun dato" in LIVE B | nodi spenti, firewall UDP 5500/5501, IP server errato nel firmware, nodi su altra rete; controllare `idf.py monitor` |
| Nodi online ma qualità bassa | guardare le barre "Componenti qualità": calibrare, correggere coordinate, aggiungere nodi su lati diversi |
| Tante tracce fantasma | calibrazione fatta con persone presenti o mobili spostati: ripeterla |
| La mappa non è casa mia | la planimetria va inserita a mano (§8) |
| Config A: nessuna rete | Wi-Fi del PC spento; su Windows serve il servizio WLAN AutoConfig |
| Vista 3D vuota | browser senza WebGL / accelerazione hardware disattivata |
| Eliminare i dati LIVE di prova | fermare il server; cancellare `backend/data/nodes_live_*.json` e `floorplan_live.json`; per lo storico cancellare `backend/data/wmi.db*` (perde anche lo storico DEMO, che viene rigenerato) |

## 19. Limiti dichiarati

- La localizzazione è probabilistica (mappa di confidenza + raggio di incertezza).
- Entità vicine (< ~1,5 m) possono fondersi; il conteggio è una stima.
- Persone immobili a lungo possono non essere rilevate.
- Nessuna identificazione di persone: non supportata dai dati e non implementata.
- Config A (solo RSSI) non localizza.
- La planimetria non è rilevata: va inserita; la ricostruzione automatica richiede precisione superiore (§11).
- Firmware ESP32 e percorso PostgreSQL/TimescaleDB scritti ma non verificati su hardware/DB reali;
  le prestazioni su hardware reale vanno misurate.

## 20. Struttura del progetto

```
AVVIA.bat                 avvio con doppio clic
CLAUDE.md                 note per lo sviluppo assistito
scripts/avvia.ps1         installazione + avvio
backend/
  app/main.py             API REST + WebSocket, serve l'interfaccia compilata
  app/manager.py          cambio modalità/sorgente, archiviazione
  app/engine/             pipeline: dsp, link_processor, fusion, tracking, classification, mapping, core
  app/sources/            simulator (DEMO), live (UDP ESP32 + RSSI del PC), csi_parse
  app/analysis.py         analisi offline (replay)
  app/analytics.py        statistiche storiche ed export
  app/backfill.py         storico DEMO simulato
  app/domain.py           nodi, planimetria, pareti, geometria
  app/storage.py          SQLite / PostgreSQL
  app/ml/                 modello PyTorch opzionale (CNN+GRU)
  tests/                  pytest
  data/                   database e configurazione LIVE (generati)
frontend/src/
  App.tsx                 layout, navigazione, selettore modalità
  pages/                  una pagina per voce di menu
  components/             FloorMap (mappa 2D), grafici, ui (pannelli, interruttori, tooltip)
  lib/                    API, WebSocket, tipi
firmware/esp32_csi/       firmware nodo ESP32 (ESP-IDF)
tools/esp32_emulator.py   emulatore di rete ESP32 per provare LIVE senza hardware
Dockerfile, docker-compose.yml
```
#   W i F i - M o t i o n - I n t e l l i g e n c e  
 