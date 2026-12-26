# Blender Web UI

Una Web UI per **Blender headless**: un backend Python (solo stdlib) guida il
vero Blender tramite `bpy` — su **Linux** (macchina di riferimento: **DGX
Spark / ARM64**, ok anche x86_64) o su **Windows x64** — e serve un frontend
web con viewport 3D **three.js** ottimizzato per l'uso da **telefono**
(touch, layout stretto, PWA installabile).

## Piattaforme — stato verificato

| | Linux / DGX | Windows x64 |
|---|---|---|
| Web UI base (scene, render) | ✅ provata | ✅ provata (clone + `start_windows.bat` + scena di esempio) |
| Servizio permanente | ✅ systemd (sezione 1) | avvio manuale via `.bat` (niente systemd) |
| Modalità Foto (TRELLIS.2) | ✅ servizio dedicato (sezione 2b) | solo sotto **WSL2** (TRELLIS.2 non supporta Windows nativo) |
| Bridge MCP | ✅ servizio dedicato | non verificato |
| Accesso da telefono (tailnet) | ✅ Tailscale Serve (sezione 3) | via app Tailscale, non verificato |

Non è un clone dell'editor desktop: è un **viewer/editor remoto** — apri le
scene `.blend`, naviga il modello, seleziona e trasforma oggetti, applica
modificatori e materiali, fai render veri (Cycles GPU / Eevee), ispeziona il
modello con sezione, misura, ghost, vista esplosa. Ogni operazione di scena
viene eseguita da Blender headless ed è **persistita subito** nel file di
lavoro.

## Funzioni principali

- **Viewport 3D** (three.js): orbita/pan/zoom touch e mouse, pivot sul punto
  toccato, gizmo oggetti (sposta/ruota/scala, spazio locale), shading
  Materiale/Solido/Wireframe, overlay Assi XYZ, sfondi, auto-rotate.
- **Viste**: rapide Prospettiva/Frontale/Laterale/Sopra, "Vista da camera"
  (posizione e FOV dalla camera di scena), Inquadra tutto / Inquadra
  selezione.
- **Outliner**: ricerca per nome, selezione (singola + Tutti/Nessuno/Inverti
  con stato di selezione Blender visibile), occhio per oggetto, Isola,
  Mostra tutto.
- **Ispezione** (stile KISTERS 3DViewStation): piano di **sezione** con
  gizmo unico (frecce di traslazione + anelli di rotazione insieme sul
  piano, slider di precisione nel pannello, avviso "tutto tagliato"),
  **misura** a 2 punti, **ghost**/trasparenza, **vista esplosa** con slider,
  annotazioni a penna (solo sessione).
- **Oggetti**: rinomina, duplica, elimina, transform numerico, apply/clear
  transform, shade smooth/flat, origin to geometry, aggiungi primitive /
  luci / camera / testo / empty.
- **Modificatori**: Bevel, Subdivision, Mirror, Array, Solidify, Decimate
  (add/apply/remove).
- **Materiali**: Principled (colore base, metallic, roughness, emission,
  alpha).
- **Animazione**: Play/Pausa delle clip GLB dalla timeline, scrub a tempo
  esatto dal pannello Properties.
- **Render**: Cycles (GPU OptiX) o Eevee, samples, risoluzione
  540p/720p/1080p, world color, film transparent, snapshot da viste
  Front/Top/Right/Prospettiva.
- **File**: apri/importa (`.blend`, `.glb`, `.obj`, `.stl`), upload, Salva,
  Salva copia, download `.glb`/`.blend`, Undo/Redo lato server.
- **Barra menu** (File / Edit / Render / Window / Help): dropdown reali con
  le voci di Blender, non un mock. Funzionano davvero — Nuovo, Apri scena,
  Apri recente, Ripristina (Revert), Salva, Salva con nome, Salva copia,
  Salva incrementale, Importa, Scarica .glb/.blend, Esci; Annulla, Ripeti,
  Cronologia annulla, Rinomina oggetto attivo, Rinomina multipla,
  Seleziona/Deseleziona tutto, Inverti, Preferenze; Render immagine, viste
  rapide, Mostra render; pannelli, Sezione, Schermo intero, screenshot
  viewport, Console di sistema (log Blender), Barra di stato, workspace,
  Nuova finestra; Manuale/Tutorial/…/Informazioni. Le voci che l'headless
  non può fare restano **disabilitate col motivo nel tooltip** — nessun
  pulsante finto. Su schermo stretto (<820px) le cinque etichette sono
  nascoste per tenere la barra dentro lo schermo: il **logo Blender** apre
  il menu con tutti e cinque (come il menu del logo nella topbar di Blender).
- **Foto → Modello**: coda di job che ricostruisce un modello da una foto
  (pipeline bpy dedicata) e lo pubblica come scena.

La matrice completa e definitiva — ogni funzione con il suo stato, inclusi
i limiti onesti — è in [`doc/FUNCTION_MATRIX.md`](doc/FUNCTION_MATRIX.md).

## Limiti onesti

Non riproducibili via job headless, e **non simulati** con pulsanti finti:
Edit Mode interattivo, Sculpt, editor a nodi (Geometry Nodes / Shader /
Compositor) come esperienza interattiva, Graph Editor / editing keyframe,
Grease Pencil, UV Editing. Il viewport è un'anteprima glTF della scena, non
il viewport Eevee in tempo reale; il render vero è il PNG Cycles/Eevee.
Dettagli e motivi voce per voce nella matrice.

## Requisiti

- Linux (sviluppato su DGX Spark, Ubuntu ARM64; ok anche x86_64) oppure **Windows x64** per la Web UI base (sezione 2c; servizi systemd e modalità Foto restano Linux/WSL2).
- **Blender 5.x** installato localmente (binario `blender` headless-capace).
  Su ARM64 serve la build Linux ARM64 di Blender.
- **Python 3** per il backend (solo stdlib per la Web UI base; componenti opzionali e test usano `requirements.txt`, vedi sotto).
- three.js è caricato da CDN (importmap) nel browser: serve connettività
  verso la CDN al primo caricamento, oppure una copia locale degli asset.
- Opzionale: **Tailscale** per esporre la UI in HTTPS solo dentro la tua
  tailnet.
- Opzionale: `gitleaks` per lo scan dei segreti in `scripts/check.sh`.
- Opzionale, per la modalità Foto: un'installazione **TRELLIS.2** funzionante (il worker gira nel suo venv) e un token Hugging Face in sola lettura per l'encoder DINOv3 (repo gated).

## Installazione da zero

```sh
git clone https://github.com/jagones84/blender-webui.git
cd blender-webui
```

Ambiente Python (componenti opzionali e test; la Web UI base è solo stdlib):

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt        # runtime componenti opzionali
.venv/bin/pip install -r requirements-dev.txt    # in più: suite di test
```

### 1. Servizio systemd (utente) — via consigliata

Lo script installa l'unit utente sostituendo nel template i percorsi reali
della tua macchina (root del repo e binario Blender):

```sh
# se Blender non è in ~/opt/blender*/blender, indica il percorso:
BLENDER_BIN=/percorso/del/tuo/blender sh scripts/install_service.sh
```

Il backend ascolta su `127.0.0.1:8082` (solo localhost). Verifica:

```sh
systemctl --user status blender-webui.service
curl http://127.0.0.1:8082/api/build
```

### 2. Avvio manuale (senza systemd)

```sh
WEBUI_ROOT="$PWD" WEBUI_PORT=8082 BLENDER_BIN=/percorso/del/tuo/blender \
  python3 source/backend/server.py
```

Variabili d'ambiente: `WEBUI_ROOT` (root del repo, default: la directory
del backend), `WEBUI_PORT` (default 8082), `BLENDER_BIN` (eseguibile
Blender usato per i job bpy e i render).

### 2b. Foto → modello 3D (opzionale)

La modalità Foto usa **TRELLIS.2** (clone separato, fuori da questo repo) e
un token Hugging Face in sola lettura per l'encoder DINOv3 (repo gated):

```sh
mkdir -p ~/.blender-webui
printf 'HF_TOKEN=%s\n' '<il-tuo-token>' > ~/.blender-webui/.env
chmod 600 ~/.blender-webui/.env
```

Il file `.env` vive **fuori dalla cartella del repo** e non va mai committato.
Il worker foto è un servizio utente separato (`blender-webui-trellis.service`):
il suo `EnvironmentFile` punta a `~/.blender-webui/.env` e il suo interprete è
il venv dell'installazione TRELLIS.2. Senza il token il servizio parte ma la
generazione fallisce con 401 sul download dell'encoder.

I template dei servizi opzionali sono in `release/`:
`blender-webui-trellis.service` (worker foto) e `blender-webui-mcp.service`
(bridge MCP). Si installano come l'unit principale, sostituendo i segnaposto
`__WEBUI_ROOT__`, `__TRELLIS_PYTHON__` (il python del venv TRELLIS.2) e
`__BLENDER_BIN__` con i percorsi reali della propria macchina. La config del
bridge si copia da `config/mcp_bridge.example.yaml` in
`~/.blender-webui/mcp_bridge.yaml` (fuori dal repo).

### 2c. Windows

La Web UI base gira anche su **Windows x64**: il backend è Python
portabile e Blender esiste per Windows. Procedura:

1. Installa **Python 3** (python.org) e **Blender 5.x** (installer o zip
   portable da blender.org). Se Blender è in
   `C:\Program Files\Blender Foundation\...` viene trovato da solo; con
   lo zip portable imposta `BLENDER_BIN` sul percorso di `blender.exe`.
2. Clona il repo; per i componenti opzionali crea il venv e installa i
   requirements come sopra.
3. Avvia con `scripts\start_windows.bat`. Apri http://127.0.0.1:8082.

Limiti su Windows: niente systemd (il servizio permanente è solo
Linux); per l'accesso da telefono si usa l'app Tailscale per Windows
(passo non verificato dagli autori). La modalità **Foto** (TRELLIS.2)
su Windows gira sotto **WSL2**: TRELLIS.2 non supporta Windows nativo
a monte. Stato completo per piattaforma nella tabella a inizio README.

### 3. Esposizione HTTPS in tailnet (opzionale)

Con Tailscale Serve (solo tailnet, niente Funnel pubblico):

```sh
tailscale serve --bg --https=8447 http://127.0.0.1:8082
```

La UI sarà su `https://<tuo-host>.<tua-tailnet>.ts.net:8447/`.
Dettagli in [`release/tailscale-serve.md`](release/tailscale-serve.md).

### 4. Uso

Apri l'URL dal browser (telefono o desktop). Da telefono puoi installarla
come PWA ("Aggiungi a schermata Home"): manifest e service worker sono
inclusi, con auto-aggiornamento del build a ogni riavvio del servizio.

All'avvio viene caricata la scena di esempio `examples/osprey.blend`
(modello V-22 Osprey ricavato da foto, 134 oggetti). Le tue scene vanno in
`data/scenes/` (file utente, **mai** nel repo: vedi `.gitignore`) oppure si
caricano da UI (Upload / Import).

## Struttura del repo

```
source/backend/    server.py (HTTP stdlib) + blender_op.py (job bpy)
source/frontend/   index.html — UI completa (three.js via importmap)
examples/          osprey.blend — scena demo tracciata
doc/               STRUCTURE.md, FUNCTION_MATRIX.md (matrice definitiva)
scripts/           check.sh (test + gitleaks), install_service.sh, start_windows.bat
release/           unit systemd (template) + nota Tailscale Serve
tests/             smoke test ed e2e headless
data/              runtime: scene utente, working.blend, job foto (gitignored)
outputs/           runtime: GLB viewport, render, log (gitignored)
```

## Come funziona

Il frontend parla con `server.py` via `/api/*`. Ogni operazione di scena
diventa un job eseguito da un processo Blender headless (`blender -b` +
`blender_op.py`) che: applica l'operazione con `bpy`, salva il file di
lavoro `data/current.blend`, riesporta il GLB del viewport e restituisce lo
stato completo della scena (oggetti, selezione, materiali, modificatori).
I job sono **serializzati** da un lock globale: mai due Blender in
parallelo sulla stessa scena. Undo/Redo = snapshot `.blend` lato server.

## Test

```sh
bash scripts/check.sh
```

Esegue la suite di smoke test contro il servizio attivo, i test e2e
headless in `tests/` e lo scan `gitleaks` su working tree e storia.
Esito atteso: `CHECK OK`.

Su Windows (solo i test Python puri, senza gli script `.sh`):

```bat
python -m unittest discover -s tests
```

Il viewport e i gesti (browser reale, CDP):

```sh
bash tests/run_e2e.sh
```

La matrice dei menu della barra — clic REALI su ogni voce abilitata, che
deve produrre un effetto concreto (job, download, dialogo, cambio DOM):

```sh
sh tests/run_menu_matrix.sh                    # su qualsiasi scena
WEBUI_URL=http://127.0.0.1:8083 sh tests/run_menu_matrix.sh --destructive
```

## Licenza

MIT — vedi [`LICENSE`](LICENSE).

La scena di esempio `examples/osprey.blend` è un modello originale creato
per questo progetto. Scene di terze parti che aggiungi in `data/` restano
fuori dal repo (gitignored) e sotto la loro licenza.
