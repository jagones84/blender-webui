# Struttura della repo — corrispondenza con Blender upstream

Riferimento: repo open source di Blender
(projects.blender.org/blender/blender), la cui radice contiene tra
l'altro `source/`, `scripts/`, `tests/`, `doc/`, `release/`,
`build_files/`, `extern/`, `intern/`. Questa repo adotta le stesse
convenzioni dove hanno senso in scala ridotta; le cartelle senza
equivalente reale (es. `build_files/`, `extern/`, `intern/` — qui non
c'è C/C++ né build system) non sono state create a vuoto.

| Cartella | Equivalente upstream | Contenuto |
|---|---|---|
| `source/backend/` | `source/` (codice applicazione) | `server.py` (HTTP stdlib), `blender_op.py` (job bpy eseguito da Blender headless), `trellis_photo_worker.py` + `trellis_multiview.py` (worker foto→3D TRELLIS.2), `trellis_preprocess.py` (stadio di preprocessing del set: cutout → specular → harmonize) |
| `source/frontend/` | `source/` (interfaccia) | `index.html` stile editor ufficiale, manifest PWA, icone |
| `scripts/` | `scripts/` | `install_service.sh` (deploy locale), `check.sh` (gate test + gitleaks) |
| `tests/` | `tests/` | `test_smoke.py`: layout repo + API `/api/state`, `/api/scenes`, Outliner; `e2e_headless.py` (viewport/gesti, CDP); `menu_matrix.py` (matrice dei menu della barra, CDP) |
| `doc/` | `doc/` | questo documento, `FUNCTION_MATRIX.md` |
| `release/` | `release/` | `blender-webui.service` (systemd --user), `tailscale-serve.md` |
| `examples/` | `release/datafiles/` + dati di test | scene di esempio distribuite con l'app; `osprey.blend` è l'unico `.blend` tracciato (eccezione documentata in `.gitignore`) |
| `data/` | (fuori repo in upstream: dati utente) | runtime: scena di lavoro, history undo/redo, uploads, scene utente — ignorato, solo `.gitkeep` |
| `outputs/` | (fuori repo in upstream: output di render) | glTF viewport, render/snapshot PNG, log Blender — ignorato, solo `.gitkeep` |
