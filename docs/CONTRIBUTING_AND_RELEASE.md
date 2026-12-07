# Contributing & Release Guide

## 1. Local Development Loop

1. Edit Go (`main.go`, `store.go`, `unicode_vi.go`), Python (`app.py`), UI (`static/index.html`), or database (`db/`).
2. Run the full verification suite:
   ```bash
   python3 scripts/validate_db.py db
   go test -v ./...
   python3 -m unittest discover -s tests -v
   ```
3. Manual smoke check:
   ```bash
   go run . --no-open
   # or
   python3 app.py
   ```

## 2. Cross-Compilation Matrix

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

## 3. Automated GitHub Release Workflow

`.github/workflows/release.yml` triggers on any pushed tag matching `v*`:
1. Sets up Go (`go-version-file: go.mod`) and Python (`3.x`).
2. Runs `python3 scripts/validate_db.py db`.
3. Runs `go test -v ./...` and `python3 -m unittest discover -s tests -v`.
4. Runs `bash scripts/build_release.sh` (producing all 7 binaries + `dist/SHA256SUMS.txt`).
5. Publishes all `dist/*` artifacts via `softprops/action-gh-release@v2`.

## 4. Release Checklist

- [ ] `python3 scripts/validate_db.py db` passes with 0 errors.
- [ ] `go test -v ./...` and `python3 -m unittest discover -s tests -v` pass.
- [ ] `bash scripts/build_release.sh` completes and `(cd dist && sha256sum -c SHA256SUMS.txt)` is 7/7 OK.
- [ ] Tag `vX.Y.Z` created and pushed to trigger CI release.
