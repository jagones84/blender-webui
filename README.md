# Blender Web UI (DGX Spark)

Web UI **generica** per Blender, costruita per questo sistema (NVIDIA DGX
Spark, ARM64/GB10): Blender ufficiale è un programma desktop e non ha una
Web UI dell'editor (l'unica interfaccia web ufficiale, Flamenco, non ha
build linux-arm64). Questa repo ricrea nel browser il layout dell'editor
ufficiale — header con menu e tab workspace, toolbar a sinistra, viewport
3D centrale, Outliner a destra, Properties sotto, timeline in basso, tema
scuro — e dietro pilota il **Blender vero** installato sulla macchina.

## Architettura

- `backend/server.py` — server HTTP stdlib Python (nessuna dipendenza),
  ascolta su `127.0.0.1:8082`, pubblicato in tailnet via Tailscale Serve
  HTTPS `:8447` → https://spark-6263.tail5c24b6.ts.net:8447/
- `backend/blender_op.py` — job runner bpy: per ogni azione il server
  esegue `blender -b runtime/current.blend --python blender_op.py -- job
  result`, che applica l'operazione sulla scena di lavoro, salva il
  `.blend`, riesporta il glTF del viewport e restituisce la lista oggetti.
  L'export glTF usa `use_visible=True`: gli oggetti nascosti (occhio
  spento, isolati via) **non** arrivano nel viewport web, coerente con la
  scena.
- `frontend/index.html` — pagina singola stile editor Blender; viewport
  **three.js** (GLTFLoader + OrbitControls, CDN jsdelivr). PWA-lite:
  manifest + icone, "Installa app" da Chrome.
- `scenes/` — scene apribili/importabili dalla UI. Default: `osprey.blend`
  (il convertiplano a mattoncini ricreato dalla foto di John).
- `runtime/` (gitignored) — scena di lavoro `current.blend`, `current.glb`,
  `render.png`, `snapshot.png`, log dell'ultima esecuzione Blender e
  `history/` (snapshot .blend per undo/redo, max 40).
- `deploy/blender-webui.service` — unit systemd --user (Restart=always).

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
  `current.blend` in `runtime/history/`; Undo/Redo ripristinano gli
  snapshot e riesportano il viewport (contatori nella barra in alto).

## Matrice funzioni (riferimento: Blender Manual ufficiale)

Verificate dal vivo via API il 2026-12-15 (suite automatica, 52 controlli):

| Funzione ufficiale (sezione Manual) | Stato |
|---|---|
| Add ▸ Mesh: Cube, UV Sphere, Ico Sphere, Cylinder, Cone, Plane, Torus, Grid, Monkey | ✅ fatto |
| Add ▸ Text, Empty, Camera | ✅ fatto |
| Add ▸ Light: Point, Sun, Spot, Area | ✅ fatto |
| Object ▸ Rename, Duplicate, Delete | ✅ fatto |
| Object ▸ Select All / Deselect All | ✅ fatto |
| Object ▸ Transform (Location/Rotation/Scale numeriche) | ✅ fatto |
| Object ▸ Apply (Location/Rotation/Scale) | ✅ fatto |
| Object ▸ Clear (Location/Rotation/Scale/All) | ✅ fatto |
| Object ▸ Shade Smooth / Shade Flat | ✅ fatto |
| Object ▸ Set Origin ▸ Origin to Geometry | ✅ fatto |
| Modifiers: Bevel (width/segments) add/apply/remove | ✅ fatto |
| Modifiers: Subdivision Surface (levels) add/apply/remove | ✅ fatto |
| Modifiers: Mirror (axis) add/apply/remove | ✅ fatto |
| Modifiers: Array (count) add/apply/remove | ✅ fatto |
| Modifiers: Solidify (thickness/offset) add/apply/remove | ✅ fatto |
| Materials ▸ Principled: Base Color, Metallic, Roughness, Emission (+strength), Alpha | ✅ fatto |
| Object ▸ Visibility: hide viewport/render per oggetto (occhio Outliner) | ✅ fatto |
| View Layer ▸ Isolate (equivalente web di Local View) | ✅ fatto (scena-intero, v. limiti) |
| Scene ▸ World color, Film Transparent | ✅ fatto |
| Render ▸ Motore Cycles (GPU OptiX) / Eevee | ✅ fatto |
| Render ▸ Samples, risoluzione preset 540p/720p/1080p | ✅ fatto |
| Render ▸ Viste rapide Front/Top/Right/Prospettiva (snapshot PNG da camera temporanea) | ✅ fatto |
| Edit ▸ Undo / Redo | ✅ fatto (snapshot .blend lato server) |
| File ▸ Open (.blend da scenes/), Import (.glb/.obj/.stl), Upload, Save copy, Download .glb/.blend | ✅ fatto (da v1) |
| Edit Mode (vertici/edge/face interattivo) | ❌ non possibile: richiede interazione continua col viewport EEVEE e la selection mode di Blender; via job headless una-per-azione non è riproducibile in modo sensato |
| Sculpt Mode | ❌ non possibile via headless (pennello interattivo in tempo reale) |
| Geometry Nodes / Shader Editor / Compositor interattivi | ❌ editor a nodi interattivi: non riprodotti; i materiali Principled base sono esposti nel pannello |
| Animation / Graph Editor / keyframe | ❌ la timeline è decorativa (dichiarato in UI): niente playback né keyframe via headless in questa UI |
| Grease Pencil | ❌ strumento di disegno interattivo, fuori scope headless |
| UV Editing | ❌ editor 2D interattivo non riprodotto |
| Altri modificatori (Boolean, Decimate, Remesh, ...) | ⚠️ non esposti in v2: tecnicamente aggiungibili con lo stesso meccanismo add/apply/remove, non ancora mappati in UI |
| Local View per-collezione / collezioni annidate | ⚠️ l'isolamento è sull'intera scena; l'Outliner è piatto (niente gerarchia collezioni) |

## Limiti onesti

- Non è l'editor Blender completo (v. matrice): modellazione = operazioni
  su oggetti via bpy, una alla volta.
- Ogni azione rilancia Blender headless: latenza di qualche secondo
  (render escluso). Il viewport three.js è un'anteprima glTF della scena,
  non il viewport EEVEE in tempo reale; il render vero è il PNG
  Cycles/Eevee.
- Eevee su questa build 5.3: il nome motore è `BLENDER_EEVEE` (l'enum
  `_NEXT` di 4.2–4.5 non esiste più); render headless verificato.
- Isola: luci e camera non vengono mai nascosti (servono al render).
- Le tab workspace e i menu testuali ricreano l'aspetto dell'editor ma
  non cambiano modalità: le funzioni sono quelle della matrice.
- Scene senza camera/luci: per il render ne vengono aggiunte di servizio
  (`WebUI_Camera`/`WebUI_Sun`).
- Solo tailnet (Tailscale Serve), nessun accesso pubblico.

## Rigenerare / operare

```sh
systemctl --user status blender-webui.service
tailscale serve status   # :8447 -> 127.0.0.1:8082
curl -s http://127.0.0.1:8082/api/state | head -c 400
```
