# Blender Web UI (DGX Spark)

Web UI **generica** per Blender, costruita per questo sistema (NVIDIA DGX
Spark, ARM64/GB10): Blender ufficiale è un programma desktop e non ha una
Web UI dell'editor (l'unica interfaccia web ufficiale, Flamenco, non ha
build linux-arm64). Questa repo ricrea nel browser il layout dell'editor
ufficiale — header con menu e tab workspace, toolbar a sinistra, viewport
3D centrale, Outliner a destra, Properties sotto, timeline in basso, tema
scuro — e dietro pilota il **Blender vero** installato sulla macchina.

## Architettura

- `source/backend/server.py` — server HTTP stdlib Python (nessuna
  dipendenza), ascolta su `127.0.0.1:8082`, pubblicato in tailnet via
  Tailscale Serve HTTPS `:8447` → https://spark-6263.tail5c24b6.ts.net:8447/
- `source/backend/blender_op.py` — job runner bpy: per ogni azione il
  server esegue `blender -b data/current.blend --python blender_op.py --
  job result`, che applica l'operazione sulla scena di lavoro, salva il
  `.blend`, riesporta il glTF del viewport in `outputs/` e restituisce la
  lista oggetti. L'export glTF usa `use_visible=True`: gli oggetti
  nascosti (occhio spento, isolati via) **non** arrivano nel viewport web,
  coerente con la scena.
- `source/frontend/index.html` — pagina singola stile editor Blender;
  viewport **three.js** (GLTFLoader + OrbitControls, CDN jsdelivr).
  PWA installabile: manifest (nome "Blender", icone 192/512/maskable)
  + service worker `source/frontend/sw.js` servito a `/sw.js`,
  strategia network-first (la cache e solo un fallback offline della
  shell: non puo mai servire una versione vecchia). "Installa app"
  da Chrome, sul telefono come WebAPK standalone.
- `examples/` — scene di esempio **versionate** (tracciate in Git).
  Default: `osprey.blend`, il convertiplano a mattoncini ricreato dalla
  foto di John. È l'unico `.blend` tracciato: eccezione esplicita e
  documentata nel `.gitignore`.
- `data/` (gitignored, solo `.gitkeep` tracciato) — dati runtime: scena
  di lavoro `current.blend`, `history/` (snapshot .blend per undo/redo,
  max 40), `uploads/`, scene salvate dall'utente in `scenes/`, file IPC
  `job.json`/`result.json`.
- `outputs/` (gitignored, solo `.gitkeep` tracciato) — output generati:
  `current.glb` (viewport), `render.png`, `snapshot.png`,
  `last_blender.log`.
- `release/blender-webui.service` — unit systemd --user (Restart=always);
  installazione con `scripts/install_service.sh`, pubblicazione tailnet
  in `release/tailscale-serve.md`.
- `tests/` — smoke test (`tests/test_smoke.py`): layout della repo +
  API di base (`/api/state`, Outliner) contro il backend attivo.
  Gate completo: `scripts/check.sh` (test + gitleaks).

## Struttura cartelle (corrispondenza con la repo originale di Blender)

La struttura replica, in scala, quella della repo open source di
Blender (projects.blender.org/blender/blender). Mappa completa in
[`doc/STRUCTURE.md`](doc/STRUCTURE.md):

| Blender (upstream) | blender-webui | Contenuto |
|---|---|---|
| `source/` | `source/` | codice: `backend/` (server + job bpy), `frontend/` (UI) |
| `scripts/` | `scripts/` | utility operative: installazione servizio, gate di verifica |
| `tests/` | `tests/` | smoke test layout + API |
| `doc/` | `doc/` | struttura e matrice funzioni |
| `release/` | `release/` | unit systemd e note di pubblicazione Tailscale Serve |
| `release/datafiles/` + dati di test | `examples/` | scene di esempio distribuite con l'app (osprey) |
| (fuori repo: dati utente) | `data/`, `outputs/` | runtime locale, ignorati da Git come i dati utente di Blender |

## Novità v2

- **Zoom senza limiti pratici**: viewport three.js/OrbitControls con
  `minDistance=0`, `maxDistance=Infinity`, pan attivo (tasto destro / due
  dita), click su un oggetto nel viewport per selezionarlo, "Zoom to fit".
  (v1 usava model-viewer, che limitava orbita e zoom e non permetteva un
  isolamento reale.)
- **Isola oggetto / sfondo**: pulsante "Isola selezionato" — a livello di
  scena bpy imposta `hide_viewport` + `hide_render` su tutti gli altri
  oggetti (nel caso Osprey spariscono `Shelf` e `Wall`, il ripiano e la
  parete): vale **sia nel viewport sia nel render PNG**. Luci e camera
  restano attive, altrimenti il render sarebbe nero. Occhio per-oggetto
  nell'Outliner (mostra/nascondi, viewport + render) e "Mostra tutto".
  Sfondo del **viewport**: Trasparente (alpha, damier), Studio, Chiaro,
  Colore solido; toggle Piano/Griglia d'appoggio del viewport. Per il
  **render** lo sfondo è quello della scena: colore World e/o
  `film_transparent` (PNG con alpha), impostabili nel pannello Scena.
- **Undo/Redo reali**: prima di ogni azione mutante il server fotografa
  `current.blend` in `data/history/`; Undo/Redo ripristinano gli
  snapshot e riesportano il viewport (contatori nella barra in alto).

## Matrice funzioni

La matrice completa funzioni ufficiali → stato (fatto / non possibile via headless, e perché) e i limiti onesti sono in [`doc/FUNCTION_MATRIX.md`](doc/FUNCTION_MATRIX.md). In sintesi: verificate dal vivo via API il 2026-12-15 (52 controlli) — primitive, luci, camera, testo, trasformazioni, modificatori principali, materiali Principled, visibilità/isolamento, Eevee e Cycles GPU, snapshot viste, undo/redo. Non riproducibili via headless: Edit Mode interattivo, Sculpt, editor a nodi, animazione/keyframe, Grease Pencil, UV Editing.

## Novita v4 — gesti touch e Foto -> Modello

**Gesti (convenzione standard three.js OrbitControls).** Mouse: sinistro
ruota, rotella zoom, destro sposta (pan). Touch: **1 dito ruota** attorno
al punto toccato (raycast che sposta il target), **2 dita trascinate
insieme = pan**, **pinch = zoom**. Il retarget del punto toccato scatta
solo col primo dito: col secondo dito il target resta fermo (in v3 il
retarget scattava a ogni pointerdown e il pan a due dita derivava in
rotazione). In UI c'e una mini-legenda gesti richiudibile (icona "?").

**Foto -> Modello.** Pulsante fotocamera nella rail di sinistra: scatta
una foto (su mobile apre la fotocamera, `capture="environment"`) o
sceglila dalla galleria, dai un nome e premi "Crea modellino". Flusso:

1. La Web UI invia la foto a `POST /api/photo_jobs`; il backend la salva
   in `data/photo_jobs/<id>/photo.<ext>` con `status.json` a
   `status: "pending"` (coda runtime, gitignorata come tutta `data/`).
2. Un controllo periodico (~ogni 10 min) legge la coda: Muse analizza
   la foto, costruisce il modello con script bpy sul Blender del DGX,
   salva la scena e marca il job `done` con il nome della scena.
3. La Web UI mostra lo stato dei job (polling leggero) e la scena pronta
   si apre dall'elenco scene come tutte le altre.

Stati: `pending` -> `done` (con `scene`) o `error` (con nota). Tempi di
lavorazione non garantiti: dipendono dal controllo periodico e dalla
complessita dell'oggetto. Endpoint: `GET /api/photo_jobs`,
`GET /api/photo_jobs/<id>`.

## Produzione

```sh
scripts/install_service.sh        # installa/aggiorna la unit e la avvia
systemctl --user status blender-webui.service
tailscale serve status            # :8447 -> 127.0.0.1:8082 (v. release/tailscale-serve.md)
curl -s http://127.0.0.1:8082/api/state | head -c 400
scripts/check.sh                  # smoke test + gitleaks
```

Repo locale, nessun remote: pubblicazione solo su decisione esplicita
di John.

## Convenzione strumento attivo (rail sinistra)

I pulsanti della rail sinistra sono veri `<button data-tool="...">`
(select, cursor, move, rotate, scale, transform, annotate, measure).
Lo strumento armato vive in UN solo posto:

- `window.__activeTool` — stringa, uno dei nomi in `TOOLS`. È la fonte di
  verità: il viewport la legge all'"inizio

## Convenzione strumento attivo (rail sinistra)

I pulsanti della rail sinistra sono veri `<button data-tool="...">`
(select, cursor, move, rotate, scale, transform, annotate, measure).
Lo strumento armato vive in UN solo posto:

- `window.__activeTool` — stringa, uno dei nomi in `TOOLS`. È la fonte di
  verità: il viewport la legge all'inizio di ogni drag a un dito per
  decidere cosa fa il drag (orbita / sposta / ruota / scala ...).
- `document.body.dataset.activeTool` — specchio per CSS e debug.
- `setActiveTool(name)` (anche `window.__setActiveTool`) — unico scrittore:
  aggiorna la variabile, il dataset e lo stato visivo `.on`/`aria-pressed`.

Test: `python3 tests/test_toolbar_touch.py --base http://127.0.0.1:8091`
(tap touch reali via CDP su ogni pulsante, asserisce stato + variabile).

## Gizmo di trasformazione (TransformControls)

Il drag di trasformazione usa il gizmo **ufficiale three.js**
(`three/addons/controls/TransformControls.js`, three 0.160.0, stessa
versione dell'importmap) — NON codice bespoke: il drag artigianale
Muovi/Ruota/Scala è stato rimosso il 2026-12-16 perché sul telefono vero
produceva trasformazioni senza senso.

- Lo strumento attivo (`window.__activeTool`) sceglie la modalità:
  move/transform → `translate`, rotate → `rotate`, scale → `scale`;
  select/cursor → gizmo scollegato. Annotate/measure: non implementati
  (dichiarato in UI, il drag resta orbita).
- Contratto con OrbitControls: `dragging-changed` →
  `controls.enabled = !value`; il drag fuori dal gizmo resta orbita.
- A fine drag (`mouseUp` + `objectChange`) la trasformazione viene
  convertita da glTF a Blender e persistita con la op API `transform`;
  il GLB si ricarica e il gizmo si riaggancia senza perdere la selezione.
