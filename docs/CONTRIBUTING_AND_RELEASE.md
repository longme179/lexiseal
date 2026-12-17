# Contributing & Release Guide

## 1. Local Development Loop

1. Edit Go (`main.go`, `store.go`, `unicode_vi.go`), Python (`app.py`), UI (`static/index.html`, `static/styles.css`, `static/app.js`), or database (`db/` via `scripts/ingest_batch.py`).
2. Run the full verification suite:
   ```bash
   python3 scripts/validate_db.py db
   go test -count=1 -race ./...
   python3 -m unittest discover -s tests -v
   node tests/test_static_js.mjs
   python3 scripts/build_web.py
   ```
3. Manual smoke checks:
   ```bash
   go run . --no-open
   # or Python fallback:
   python3 app.py
   # or Static Web Mode:
   python3 -m http.server 8787 --directory web_dist
   ```

## 2. Cross-Compilation Matrix (Desktop Binaries)

`scripts/build_release.sh` builds 6 single-file binaries with `CGO_ENABLED=0` and `-trimpath -ldflags="-s -w"`, then assembles a macOS Universal binary:

| Output Binary | `GOOS` | `GOARCH` | Format |
|---|---|---|---|
| `dist/lexiseal-linux-amd64` | `linux` | `amd64` | ELF 64-bit |
| `dist/lexiseal-linux-arm64` | `linux` | `arm64` | ELF 64-bit |
| `dist/lexiseal-darwin-amd64` | `darwin` | `amd64` | Mach-O 64-bit |
| `dist/lexiseal-darwin-arm64` | `darwin` | `arm64` | Mach-O 64-bit |
| `dist/lexiseal-darwin-universal` | `darwin` | `amd64` + `arm64` | Mach-O Fat (`0xCAFEBABE`) |
| `dist/lexiseal-windows-amd64.exe` | `windows` | `amd64` | PE32+ |
| `dist/lexiseal-windows-arm64.exe` | `windows` | `arm64` | PE32+ |

### macOS Universal Binary (`scripts/make_macos_universal.py`)

Combines `lexiseal-darwin-amd64` and `lexiseal-darwin-arm64` into a big-endian Mach-O Fat binary (`0xCAFEBABE`, `nfat_arch = 2`) with `ALIGN_POW = 14` (`16384`-byte page alignment required by Apple Silicon).

## 3. Vercel Static Web Build & Auto-Deploy

- **Static Build (`scripts/build_web.py`)**: Runs `scripts/validate_db.py db`, then outputs `web_dist/` containing `index.html` (from `static/index.html`), `assets/logo.svg`, `db/manifest.json`, and `db/packs/*.json`.
- **Vercel Config (`vercel.json`)**: Configures `buildCommand: "python3 scripts/build_web.py"`, `outputDirectory: "web_dist"`, and `Cache-Control: public, max-age=0, must-revalidate` for `/db/(.*)`.
- **CI Auto-Deploy (`.github/workflows/deploy-vercel.yml`)**: Triggers on `push` to `main` and `workflow_dispatch`; runs DB validation, Go tests, Python tests, `build_web.py`, and deploys to Vercel production using GitHub Secrets `VERCEL_TOKEN`, `VERCEL_ORG_ID`, and `VERCEL_PROJECT_ID` (skips gracefully if secrets are not configured).

## 4. Automated GitHub Release Workflow

`.github/workflows/release.yml` triggers on any pushed tag matching `v*`:
1. Sets up Go (`go-version-file: go.mod`) and Python (`3.x`).
2. Runs `python3 scripts/validate_db.py db`.
3. Runs `go test -v ./...` and `python3 -m unittest discover -s tests -v`.
4. Runs `bash scripts/build_release.sh` (producing all 7 binaries + `dist/SHA256SUMS.txt`).
5. Publishes all `dist/*` artifacts via `softprops/action-gh-release@v2`.

## 5. Release Checklist

- [ ] Bump `VERSION` (and fallback version string in `static/index.html`).
- [ ] `python3 scripts/validate_db.py db` passes with 0 errors.
- [ ] `go test -count=1 -race ./...`, `python3 -m unittest discover -s tests -v`, `node tests/test_static_js.mjs`, and `python3 scripts/build_web.py` pass.
- [ ] `bash scripts/build_release.sh` completes and `(cd dist && sha256sum -c SHA256SUMS.txt)` is 7/7 OK.
- [ ] Tag `vX.Y.Z` created and pushed to trigger CI release.
