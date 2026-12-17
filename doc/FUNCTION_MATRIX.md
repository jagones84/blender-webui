# Matrice funzioni e limiti — Blender Web UI

Estratto dal README (v2) e mantenuto qui come documento di riferimento.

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
| Outliner ▸ Ricerca per nome: filtro live sulle righe, click = seleziona (come KISTERS "Search by Name") | ✅ fatto (solo viewport) |
| View ▸ Trasparenza/Ghost sul selezionato: opacità regolabile, materiale clonato nel viewport (come KISTERS "Ghost") | ✅ fatto (solo viewport, non tocca il .blend) |
| View ▸ Piano di sezione (slice) v2: piano three.js (clippingPlanes) + FRECCIA NORMALE visibile, gizmo TransformControls sul piano in spazio locale (Sposta = lungo la normale, Ruota = inclina; pattern xeokit/KISTERS), preset asse X/Y/Z, posizione, inclinazione nel pannello rail sinistro; taglio netto verificato (pixel lato tagliato = 0) | ✅ fatto (solo viewport, non tocca il .blend) |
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
| Animation ▸ Playback animazione di scena (clip GLB, es. ventola turbofan) col Play della timeline | ✅ fatto (AnimationMixer three.js; senza clip il Play resta auto-rotazione) |
| Graph Editor / keyframe editing | ❌ non possibile: niente editing di keyframe via headless in questa UI |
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
- Ricerca, Ghost e Sezione sono strumenti di anteprima del viewport three.js
  (controlli Sezione nel pannello aperto dal pulsante nel rail sinistro):
  non modificano il .blend e non compaiono nel render (per un taglio o una
  trasparenza permanenti servono le op di scena/materiale esistenti).
- Le tab workspace e i menu testuali ricreano l'aspetto dell'editor ma
  non cambiano modalità: le funzioni sono quelle della matrice.
- Scene senza camera/luci: per il render ne vengono aggiunte di servizio
  (`WebUI_Camera`/`WebUI_Sun`).
- Solo tailnet (Tailscale Serve), nessun accesso pubblico.
