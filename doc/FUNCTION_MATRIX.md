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
| View ▸ Sezione trovabile (fix 2026-12-17): pulsante nel rail sinistro con icona cubo tagliato + ETICHETTA testo "Sezione" (prima: sola icona a semicerchio, scambiata per il contrasto e mai trovata sul telefono) | ✅ fatto |
| View ▸ Avviso "tutto tagliato" (fix 2026-12-17): sezione attiva + piano oltre il modello (bbox interamente sul lato scartato) → banner persistente nel viewport "Tutto tagliato dal piano di sezione — sposta il piano o disattivalo dal pannello Sezione"; sparisce appena una parte torna visibile | ✅ fatto (solo viewport) |
| View ▸ Rotazione completa della sezione (fix 2026-12-17): pannello Sezione con DUE slider — Inclinazione (−90..+90°) e Rotazione (−180..+180°) — che compongono la normale su tutta la sfera (normale = R_rotazione · R_inclinazione · asse scelto), quindi taglio diagonale in qualsiasi direzione senza gizmo; gizmo Ruota e slider SINCRONIZZATI nei due sensi (dopo un drag degli anelli gli slider mostrano i valori equivalenti e toccare Posizione NON cancella più la rotazione); pulsante "Piano dritto" accanto a "Centra piano" = rotazioni a 0, normale esattamente sull asse scelto | ✅ fatto (solo viewport) |
| View ▸ Gizmo UNICO della sezione (2026-12-17, Fase A — John: "rotazione e spostamento insieme, stessi assi, dalla figura faccio tutto"): sul piano UN solo gizmo con frecce di TRASLAZIONE e anelli di ROTAZIONE visibili e attivi CONTEMPORANEAMENTE (due TransformControls r160 sulla stessa ancora: tc translate + tcR rotate, spazio locale, Z locale = normale), coordinati via dragging-changed (mentre uno trascina l'altro è disabilitato agli eventi ma resta visibile); il toggle Gizmo Sposta/Ruota nel pannello è RIMOSSO, restano slider Posizione/Inclinazione/Rotazione + Asse + Centra piano + Piano dritto, sincronizzati nei due sensi col gizmo; maniglie ingrandite sul piano (setSize 1.45) per essere prendibili col dito. Verificato headless a 363×800: drag freccia Z → constant Δ=6.13 con normale invariata (dot=1.0) e solo tc in drag; drag anello X → normale ruotata (dot=0.816, ≈35°) con solo tcR in drag e slider aggiornati (Inclinazione 35°); slider Posizione/Inclinazione muovono piano e gizmo; banner tutto-tagliato invariato | ✅ fatto (solo viewport) |
| File ▸ Selettore scena veritiero (fix 2026-12-17): il menu in alto mostra la scena REALMENTE caricata (backend: `current_scene` in /api/state, persistita a ogni open_scene/upload in data/current_scene.txt) col nome file completo senza percorso (es. "osprey.blend", "elicottero.blend"); prima forzava sempre "osprey." anche con altre scene caricate | ✅ fatto |
| View ▸ Box di selezione (fix 2026-12-17): nessun box intorno al modello al caricamento; il BoxHelper compare SOLO su selezione esplicita da Outliner ed è CIANO (0x33d6ff), non arancione come il piano di sezione (prima: box arancione su tutto il modello già all'apertura, confuso con lo slice) | ✅ fatto (solo viewport) |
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
