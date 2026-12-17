# Matrice funzioni e limiti — Blender Web UI

Estratto dal README (v2) e mantenuto qui come documento di riferimento.

## Matrice funzioni (riferimento: Blender Manual ufficiale)

Verificate dal vivo via API il 2026-12-15 (suite automatica, 52 controlli) e,
per le voci Fase B, end-to-end in headless a 363×800 il 2026-12-17
(24/24 controlli Fase B + regressioni sezione/pivot/misura/salvataggio/Play):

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
| View ▸ Shading viewport (Fase B, 2026-12-17): select nel pannello Vista — Materiale (materiali del GLB) / Solido (un unico materiale piatto condiviso, gli originali sono conservati e ripristinati) / Wireframe (flag sui materiali correnti); il piano di sezione resta attivo in tutte le modalità; con il Ghost attivo, cambiare shading lo spegne prima (niente stati misti) | ✅ fatto (solo viewport) |
| View ▸ Overlay Assi XYZ (Fase B): checkbox nel pannello Vista, AxesHelper dimensionato sul raggio del modello a ogni "inquadr a tutto" | ✅ fatto (solo viewport) |
| View ▸ Viste dirette viewport (Fase B): pulsanti Prospettiva/Frontale/Laterale/Sopra nel pannello Vista — stesse viste di timeline prev/next ma con un tocco solo (applyView: Frontale allineata all'asse Z three a 0.993, Sopra all'asse Y a 0.9998) | ✅ fatto (solo viewport) |
| View ▸ Vista da camera di scena (Fase B): pulsante "Da camera" — posizione/orientamento dal transform Blender della camera (stato backend), FOV calcolato dal suo lens (sensore 36mm, fit orizzontale; verificato: posizione esatta a 1e-15, FOV 72.22° = atteso per lens 52mm sull'aspect reale del canvas); uscendo con una vista rapida o "inquadr a tutto" FOV e up tornano standard (45°, Y). Il render vero dalla camera resta il pulsante Render | ✅ fatto (solo viewport; FOV approssimato dal lens, dichiarato) |
| View ▸ Inquadra selezione (Fase B): pulsante nella barra rapida (icona cursore) — centra il target sul centro bbox dell'oggetto selezionato e imposta la distanza di fit sulla sua sfera (stessa formula di "inquadr a tutto"; verificato: errore sul centro 2e-16, distanza = formula esatta) | ✅ fatto (solo viewport) |
| View ▸ Vista esplosa (Fase B, stile KISTERS Exploded View): slider 0–100% nel pannello Ispezione — le parti (figli della radice parti: se il modello ha un unico figlio non-mesh, es. l'EMPTY "AIRCRAFT" dell'Osprey, si scende in esso) si allontanano dal centro in proporzione alla distanza (offset convertito nello spazio locale del parent); verificato: distanza Fuselage↔ProbeTip ×1.600 esatto a fattore 0.6, ripristino esatto a 0; si azzera da sola se si trascina un oggetto col gizmo | ✅ fatto (solo viewport, non tocca il .blend) |
| Object ▸ Invert Selection + stato selezione visibile (Fase B): pulsante "Inverti" nell'Outliner (accanto a Tutti/Nessuno); lo stato `selected` di Blender è nello stato backend e le righe Outliner degli oggetti selezionati (diversi dall'attivo) hanno la barra azzurra (classe bsel). Bug trovati e corretti nell'audit: (1) select_all non persisteva (ogni job bpy riparte dal file: senza salvataggio l'inversione ripartiva dalla selezione vecchia e sembrava non fare nulla) — ora salva; (2) l'export GLB azzerava la selezione prima del dump di stato — ora la preserva e la ripristina dopo l'export. Costo noto: select_all ora salva+riesporta, qualche secondo sulle scene grandi | ✅ fatto |
| Animation ▸ Scrub timeline (Fase B): blocco "Animazione" nelle Properties, visibile solo se la scena ha clip — slider Tempo che posa la scena a un tempo esatto (mixer.setTime) e mette in pausa; durante il Play lo slider segue il tempo. Dettaglio three r160: le azioni vanno attivate col play e NON in pausa durante setTime (un'azione in pausa ha timeScale effettivo 0 e setTime non la muove); verificato sul turbofan: scrub 50% → quaternione rotore ruotato (dot 0.033), scrub 0% → posa iniziale esatta (dot 1.0) | ✅ fatto (solo viewport) |
| Modifiers: Decimate (ratio) add/apply/remove (Fase B) | ✅ fatto |
| File ▸ Apertura file modello (.glb/.gltf/.obj/.stl) — FIX 2026-12-17 sera (segnalato da John sul live): prima il file veniva AGGIUNTO alla scena di default (Osprey) preparata dal server → aprendo il trimmer .glb si vedeva il convertiplano (164 oggetti invece di 30). Ora `import_file` svuota la scena (solo oggetti; settings/world della base restano) prima di importare. Verificato su istanza OMBRA: osprey (134) → trimmer.glb (30 oggetti, niente Fuselage) → osprey (134), GLB servito coerente a ogni passo | ✅ fatto (fix) |
| View ▸ GLB viewport versionato per contenuto (2026-12-17 sera): `/files/current.glb` è un path unico condiviso da tutte le scene; il frontend ora lo carica con `?v=<glb_version>` (sha256 del file calcolato dal server e incluso nello stato), così nessuna cache (browser/service worker) può mostrare il modello della scena precedente dopo un cambio scena | ✅ fatto (fix) |
| Foto ▸ Render e foto PER-JOB (FIX 2026-12-17 sera, segnalato da John: "mette sempre la foto del turbofan"): l'unica immagine render in app era `/files/render.png` condiviso (ultimo render della scena live, fermo al turbofan del 16 dic). Ora ogni job espone i SUOI file: endpoint `GET /api/photo_jobs/<id>/render` e `/photo` + pulsanti Foto/Render nella riga del job. Verificato su OMBRA: upload foto di test → job creato con quella foto (md5 identico); endpoint render/foto del job trimmer → byte identici ai file del job; form foto resettato dopo l'invio (stesso file riselezionabile) | ✅ fatto (fix) |
| View ▸ Export viewport fedele al render (FIX 2026-12-17 sera): (1) `export_apply=True` — prima i modificatori non applicati (BEVEL su ogni parte delle scene da foto) sparivano dal viewport: blocchi spigolosi in app, smussati nel render; (2) i piani backdrop da render delle scene da foto (regola geometrica conservativa: mesh piatta, lato sottile ≤1% dell'estensione, estensione ≥3× la parte solida più grande — es. "Ground" 40×40 sotto un modello di 4 unità) sono ESCLUSI dall'export viewport (restano nel .blend e nel render): prima dominavano l'inquadratura come una lastra bianca estranea; (3) luci viewer rinforzate (hemisphere 1.0, fill direzionale senza ombre, exposure 1.12) per i materiali scuri da foto. Verificato su OMBRA: trimmer senza Ground nel viewport, frame 1.16×3.99 invece di 40×40, smussi visibili, pixel quasi-neri nella zona modello 17.7% → 10.5% | ✅ fatto (fix) |
| View ▸ Proiezione ortografica viewport | ⚠️ non esposta: il viewport usa sempre la proiezione prospettica; le viste rapide cambiano la direzione, non la proiezione. Le viste ortogonali vere sono gli snapshot render Front/Top/Right |
| View ▸ Ombre viewport | ⚠️ sempre attive (shadow map three.js), non disattivabili da UI in v1.0 |
| Selezione multipla (Ctrl+click / box) come stato di editing | ⚠️ lo STATO di selezione Blender è visibile e modificabile in blocco (Tutti/Nessuno/Inverti), ma le operazioni di editing agiscono sull'oggetto attivo, come già per Duplicate/Delete |
| Confronto modelli/versioni (KISTERS Compare) | ❌ non in v1.0: richiede doppia scena/viewport sincronizzati; fuori scope per questa UI |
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
| Altri modificatori (Boolean, Remesh, ...) | ⚠️ non esposti in v1.0: Boolean richiede un oggetto target (la UI dei modificatori non ha un selettore oggetti); Remesh/altri aggiungibili con lo stesso meccanismo add/apply/remove. Decimate è stato aggiunto in Fase B (v. sopra) |
| Local View per-collezione / collezioni annidate | ⚠️ l'isolamento è sull'intera scena; l'Outliner è piatto (niente gerarchia collezioni) |
| Barra menu ▸ **File** (2026-12-18): tutte voci reali — Nuovo (op `new_scene`, scena di avvio; il selettore scena mostra "Nuova scena (non salvata)", nessuna bugia sul nome), Apri scena, Apri recente (sottomenu dalla lista realmente aperta dal server, `/api/recent` + "Svuota elenco recenti"), Ripristina (Ricarica dal file su disco, con conferma), Salva, Salva con nome (op `save_as`: salva in data/scenes/ E diventa la scena di lavoro), Salva copia, Salva incrementale (op `save_incremental`: `nome_NNN.blend` col primo numero libero), Importa file, Scarica viewport .glb, Scarica scena .blend, Esci (salva e chiude la scheda). **Recupera** è un sottomenu reale: elenca i punti di recupero dalla cronologia (`/api/history` → `snapshots`) e ne ripristina uno con `restore_snapshot` | ✅ fatto |
| Barra menu ▸ **Edit**: Annulla / Ripeti / **Cronologia annulla** (sottomenu con gli ultimi 10 passi, op `undo_to` N passi in un colpo), Rinomina oggetto attivo (focus sul campo), **Rinomina multipla** (op `batch_rename`: trova/sostituisci su tutti i nomi, conteggio nel messaggio), Selezione — Seleziona/Deseleziona tutto, Inverti (stesse op `select_all` dell'Outliner), **Blocca modalità oggetto** (Lock Object Modes: toggle reale — impedisce di selezionare un oggetto di TIPO diverso dall'attivo, l'analogo onesto delle modalità Blender che qui non esistono), Preferenze (apre i pannelli Properties) | ✅ fatto |
| Barra menu ▸ **Render**: Render immagine (F12, stesso pulsante Render), **Render animazione** (Ctrl+F12, op `render_animation`: sequenza PNG in `outputs/anim/frame_####.png`, range limitato a 24 frame per click col motivo nello status, playback in vista con la barra anim), **Render audio** (op `render_audio`: mixdown bpy `sound.mixdown` → `outputs/scene_audio.wav`; errore onesto se la scena non ha audio), Viste rapide Frontale/Sopra/Laterale/Prospettiva, Mostra ultimo render (F11), **Vista animazione** (Ctrl+F11: riproduce l'ultima sequenza davvero renderizzata, `GET /api/anim` + `/files/anim/frame_####.png`), Torna alla vista 3D, **Blocca interfaccia** (Lock Interface: con ON la UI si blocca davvero mentre Blender lavora) | ✅ fatto |
| Barra menu ▸ **Window**: Mostra/nascondi pannelli, Pannello Sezione, Legenda gesti, Vista 3D, Ultimo render, Schermo intero (fullscreen del browser), Salva screenshot viewport (PNG dal canvas three.js), **Console di sistema** (pannello con la coda reale del log Blender, `GET /api/log`, aggiornata ogni 3 s), **Barra di stato** (mostra/nascondi la pill di stato), Nuova finestra, Workspace successivo/precedente (cicla le tab, che ora cambiano davvero il layout) | ✅ fatto |
| Barra menu ▸ **File ▸ Recupera…** (Recover): sottomenu con i punti di recupero REALI dal server (`GET /api/history` → `snapshots` con timestamp, i file `data/history/snap_*.blend`), op `restore_snapshot` ripristina lo stato scelto (lo stato attuale resta annullabile); lista vuota = voce disabilitata col motivo | ✅ fatto |
| Workspaces (tab della topbar): **funzionanti** come layout predefiniti (Blender manual ▸ Window System ▸ Workspaces) — Layout/Modeling/Shading (pannelli Properties, focus sul campo giusto), Animation (pannello chiuso), Rendering (mostra il risultato render + barra anim); gli editor che non esistono headless (Sculpting, UV Editing, Compositing, Geometry Nodes, Scripting) mostrano una **card onesta** che lo dichiara, mai un editor finto | ✅ fatto |
| Barra menu ▸ **Help**: Manuale, Tutorial, Supporto, Community, Scorciatoie da tastiera, Segnala un bug, Sito Blender, Development Fund, Blender Store (link ufficiali in nuova scheda) + Informazioni (versione headless e build della Web UI da `/api/build`) | ✅ fatto |
| Barra menu ▸ **raggiungibilità su telefono** (fix 2026-12-18, trovato dall'hit-test headless): sotto 820px il CSS nasconde `.menu` (barra dentro lo schermo) — a 412px ogni etichetta aveva larghezza 0, quindi **da telefono nessun menu era raggiungibile**. Ora il **logo Blender è un pulsante-menu** (`data-menu="_root"`) che apre File/Edit/Render/Window/Help (è un menu anche nella topbar di Blender); verificato a 412×915: logo colpibile, 5 voci, ogni dropdown dentro il viewport con tutte le voci colpibili | ✅ fatto (fix) |
| Barra menu ▸ **sottomenu che si chiudeva subito** (fix 2026-12-18, stessa verifica): cliccando una voce con sottomenu (Apri recente, Cronologia annulla) il click risaliva fino all'handler "click fuori" DOPO che il sottomenu aveva rimpiazzato i figli del dropdown — il target era ormai staccato, `contains()` falso, dropdown chiuso all'istante: il sottomenu era inutilizzabile. Ora le voci fermano la propagazione (`e.stopPropagation()`) e l'handler usa `composedPath()` (congelato al dispatch). La matrice ora verifica che il sottomenu resti APERTO e con le voci colpibili, non solo che i testi esistano | ✅ fatto (fix) |
| Barra menu ▸ **fix 2026-12-18** (trovato dalla matrice dei menu su istanza nuova): su un'installazione fresca `data/current_scene.txt` non esisteva → il selettore scena mostrava "Nuova scena" mentre la scena di lavoro era davvero `examples/osprey.blend`, e **File ▸ Apri scena** rispondeva "Nessuna scena selezionata". Ora `ensure_runtime()` registra l'origine quando semina `current.blend` dalla scena di default | ✅ fatto (fix) |
| Barra menu ▸ verifica (2026-12-18): **test nuovo `tests/menu_matrix.py`** (headless Chrome + CDP, clic REALI via `Input.dispatchMouseEvent` perché un `.click()` JS non è un gesto utente: fullscreen e download si comportano diversamente) — apre ogni menu, clicca ogni voce ABILITATA e pretende un effetto concreto (job concluso senza errore, download, dialogo, cambio di classe/stile/DOM, `window.open`, messaggio di stato); verifica anche che ogni voce disabilitata abbia il motivo nel tooltip e che i due sottomenu elenchino dati reali. Esito su istanza ombra (fresh, `--destructive`): **59/59 PASS, 0 errori console, 0 HTTP ≥400** | ✅ fatto |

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
- Le tab workspace ora cambiano DAVVERO il layout (pannelli e viste), come
  i workspace di Blender; gli editor non riproducibili headless (sculpt, UV,
  node editor, text editor) lo dichiarano con una card onesta invece di
  fingersi disponibili. I menu della barra (File / Edit / Render / Window /
  Help) sono dropdown reali e OGNI voce esegue un'azione vera (op dedicate:
  `new_scene`, `save_as`, `save_incremental`, `undo_to`, `batch_rename`,
  `render_animation`, `render_audio`, `restore_snapshot`) oppure è un
  sottomenu con dati reali; nessuna voce è più un placeholder disabilitato
  (le uniche voci disabilitate sono i "nessun dato" onesti dentro i
  sottomenu: cronologia/recenti vuoti).
- Scene senza camera/luci: per il render ne vengono aggiunte di servizio
  (`WebUI_Camera`/`WebUI_Sun`).
- Solo tailnet (Tailscale Serve), nessun accesso pubblico.
