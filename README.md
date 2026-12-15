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
- `frontend/index.html` — pagina singola stile editor Blender; il viewport
  usa `<model-viewer>` (CDN jsdelivr) sul glTF corrente: orbita/zoom da
  mouse e touch. PWA-lite: manifest + icone, "Installa app" da Chrome.
- `scenes/` — scene apribili/importabili dalla UI. Default: `osprey.blend`
  (il convertiplano a mattoncini ricreato dalla foto di John).
- `runtime/` (gitignored) — scena di lavoro `current.blend`, `current.glb`,
  `render.png`, log dell'ultima esecuzione Blender.
- `deploy/blender-webui.service` — unit systemd --user (Restart=always).

## Azioni reali (verificate end-to-end il 2026-12-15)

Apri scena da `scenes/` (.blend) · importa .glb/.obj/.stl · upload dal
browser (.blend/.glb/.obj/.stl) · Outliner con selezione · transform
numeriche (location/rotation/scale) · aggiungi primitiva
(cube/sphere/cylinder/plane/cone/text) · duplica · elimina · colore
materiale · render Cycles **GPU OptiX** (GB10) · salva copia .blend in
`scenes/` · scarica .glb e .blend correnti.

## Limiti onesti

- Non è l'editor Blender completo: niente edit mode, sculpt, nodi,
  animazione/keyframe (la timeline è decorativa, dichiarato in UI).
  Modellazione = operazioni su oggetti via bpy, una alla volta.
- Ogni azione rilancia Blender headless: latenza di qualche secondo
  (render escluso). Il viewport è un'anteprima glTF, non il viewport
  EEVEE in tempo reale; il render vero è il PNG Cycles.
- Le tab workspace e i menu testuali ricreano l'aspetto dell'editor ma
  non cambiano modalità: le funzioni sono quelle elencate sopra.
- Scene senza camera/luci: per il render ne vengono aggiunte di servizio
  (`WebUI_Camera`/`WebUI_Sun`).
- Solo tailnet (Tailscale Serve), nessun accesso pubblico.

## Rigenerare / operare

```sh
systemctl --user status blender-webui.service
tailscale serve status   # :8447 -> 127.0.0.1:8082
curl -s http://127.0.0.1:8082/api/state | head -c 400
```
