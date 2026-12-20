package main

import (
	"context"
	"embed"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"io/fs"
	"mime"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"syscall"
	"time"
)

//go:embed VERSION static/* assets/logo.svg assets/og-preview.jpg assets/fonts/* db/manifest.json db/packs/*.json
var embeddedFS embed.FS

func embeddedAppVersion() string {
	raw, err := embeddedFS.ReadFile("VERSION")
	if err != nil {
		return "dev"
	}
	if v := strings.TrimSpace(string(raw)); v != "" {
		return v
	}
	return "dev"
}

const (
	maxBodyBytes = 10 * 1024 * 1024 // 10 MB
	strictCSP    = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)

func writeEmbedFileAtomic(embedPath, dest string) error {
	if _, err := os.Stat(dest); err == nil {
		return nil // Do not overwrite existing files
	}
	data, err := embeddedFS.ReadFile(embedPath)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(dest), 0o755); err != nil {
		return err
	}
	tmpFile, err := os.CreateTemp(filepath.Dir(dest), ".tmp_seed_*")
	if err != nil {
		return err
	}
	tmpName := tmpFile.Name()
	if _, err := tmpFile.Write(data); err != nil {
		_ = tmpFile.Close()
		_ = os.Remove(tmpName)
		return err
	}
	if err := tmpFile.Close(); err != nil {
		_ = os.Remove(tmpName)
		return err
	}
	if err := os.Rename(tmpName, dest); err != nil {
		_ = os.Remove(tmpName)
		return err
	}
	return nil
}

func seedDBFromEmbed(targetDBDir string) error {
	packsDir := filepath.Join(targetDBDir, "packs")
	if err := os.MkdirAll(packsDir, 0o755); err != nil {
		return err
	}
	var nonManifest []string
	var manifestPath string
	if err := fs.WalkDir(embeddedFS, "db", func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		if path == "db/manifest.json" {
			manifestPath = path
		} else {
			nonManifest = append(nonManifest, path)
		}
		return nil
	}); err != nil {
		return err
	}
	// Write all packs first, then manifest.json last so an interrupted seed is retried.
	for _, p := range nonManifest {
		rel, err := filepath.Rel("db", p)
		if err != nil {
			return err
		}
		if err := writeEmbedFileAtomic(p, filepath.Join(targetDBDir, rel)); err != nil {
			return err
		}
	}
	if manifestPath != "" {
		if err := writeEmbedFileAtomic(manifestPath, filepath.Join(targetDBDir, "manifest.json")); err != nil {
			return err
		}
	}
	return nil
}

func fileExists(p string) bool {
	_, err := os.Stat(p)
	return err == nil
}

func resolveAndSeedDB(flagDBDir string) (string, error) {
	if flagDBDir != "" {
		absDir, err := filepath.Abs(flagDBDir)
		if err != nil {
			return "", err
		}
		if !fileExists(filepath.Join(absDir, "manifest.json")) {
			if err := seedDBFromEmbed(absDir); err != nil {
				return "", err
			}
		}
		return absDir, nil
	}

	// 1. Prefer ./db if manifest.json exists
	if cwd, err := os.Getwd(); err == nil {
		cwdDB := filepath.Join(cwd, "db")
		if fileExists(filepath.Join(cwdDB, "manifest.json")) {
			return cwdDB, nil
		}
	}

	// 2. Try <exe_dir>/db
	if exePath, err := os.Executable(); err == nil {
		exeDB := filepath.Join(filepath.Dir(exePath), "db")
		if fileExists(filepath.Join(exeDB, "manifest.json")) {
			return exeDB, nil
		}
		if err := seedDBFromEmbed(exeDB); err == nil {
			return exeDB, nil
		}
	}

	// 3. Fallback to UserConfigDir/lexiseal/db
	cfgDir, err := os.UserConfigDir()
	if err != nil {
		return "", err
	}
	userDB := filepath.Join(cfgDir, "lexiseal", "db")
	if !fileExists(filepath.Join(userDB, "manifest.json")) {
		if err := seedDBFromEmbed(userDB); err != nil {
			return "", err
		}
	}
	return userDB, nil
}

func resolveUserDir(flagDBDir, resolvedDBDir, flagUserDir string) (string, error) {
	if flagUserDir != "" {
		return filepath.Abs(flagUserDir)
	}
	if flagDBDir != "" {
		return filepath.Join(resolvedDBDir, "user-data"), nil
	}
	cfgDir, err := os.UserConfigDir()
	if err != nil {
		return filepath.Join(resolvedDBDir, "user-data"), nil
	}
	return filepath.Join(cfgDir, "lexiseal", "user-data"), nil
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	raw, err := json.Marshal(payload)
	if err != nil {
		http.Error(w, `{"error":"json marshal failed"}`, http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_, _ = w.Write(raw)
}

func handleStoreError(w http.ResponseWriter, err error) {
	var ve *ValidationError
	var nfe *NotFoundError
	var ce *ConflictError
	switch {
	case errors.As(err, &ve):
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": ve.Error()})
	case errors.As(err, &nfe):
		writeJSON(w, http.StatusNotFound, map[string]string{"error": nfe.Error()})
	case errors.As(err, &ce):
		writeJSON(w, http.StatusConflict, map[string]string{"error": ce.Error()})
	default:
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
	}
}

func readLimitedBody(r *http.Request) ([]byte, error) {
	defer r.Body.Close()
	limited := io.LimitReader(r.Body, maxBodyBytes+1)
	raw, err := io.ReadAll(limited)
	if err != nil {
		return nil, &ValidationError{Msg: "Failed to read request body."}
	}
	if len(raw) == 0 || len(raw) > maxBodyBytes {
		return nil, &ValidationError{Msg: "Request body empty or exceeds 10 MB limit."}
	}
	return raw, nil
}

func newRouter(store *DictStore) http.Handler {
	mux := http.NewServeMux()

	serveIndex := func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			w.Header().Set("Allow", "GET")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
			return
		}
		if r.URL.Path != "/" && r.URL.Path != "/index.html" {
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "Endpoint not found"})
			return
		}
		htmlBytes, err := embeddedFS.ReadFile("static/index.html")
		if err != nil {
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "UI not found"})
			return
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write(htmlBytes)
	}
	mux.HandleFunc("/", serveIndex)
	mux.HandleFunc("/index.html", serveIndex)

	mux.HandleFunc("/static/", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			w.Header().Set("Allow", "GET")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
			return
		}
		name := strings.TrimPrefix(r.URL.Path, "/static/")
		if name == "" || strings.ContainsAny(name, `/\`) || strings.Contains(name, "..") {
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "Asset not found"})
			return
		}
		var contentType string
		switch {
		case strings.HasSuffix(name, ".css"):
			contentType = "text/css; charset=utf-8"
		case strings.HasSuffix(name, ".js"):
			contentType = "application/javascript; charset=utf-8"
		default:
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "Asset not found"})
			return
		}
		assetBytes, err := embeddedFS.ReadFile("static/" + name)
		if err != nil {
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "Asset not found"})
			return
		}
		w.Header().Set("Content-Type", contentType)
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write(assetBytes)
	})

	mux.HandleFunc("/og-preview.jpg", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet && r.Method != http.MethodHead {
			w.Header().Set("Allow", "GET, HEAD")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
			return
		}
		imgBytes, err := embeddedFS.ReadFile("assets/og-preview.jpg")
		if err != nil {
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "Preview image not found"})
			return
		}
		w.Header().Set("Content-Type", "image/jpeg")
		w.Header().Set("Cache-Control", "public, max-age=86400")
		w.WriteHeader(http.StatusOK)
		if r.Method != http.MethodHead {
			_, _ = w.Write(imgBytes)
		}
	})

	mux.HandleFunc("/assets/logo.svg", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			w.Header().Set("Allow", "GET")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
			return
		}
		svgBytes, err := embeddedFS.ReadFile("assets/logo.svg")
		if err != nil {
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "Logo not found"})
			return
		}
		w.Header().Set("Content-Type", "image/svg+xml; charset=utf-8")
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write(svgBytes)
	})

	mux.HandleFunc("/assets/fonts/", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			w.Header().Set("Allow", "GET")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
			return
		}
		name := strings.TrimPrefix(r.URL.Path, "/assets/fonts/")
		if name == "" || strings.ContainsAny(name, `/\`) || strings.Contains(name, "..") {
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "Font not found"})
			return
		}
		var contentType string
		switch {
		case strings.HasSuffix(name, ".woff2"):
			contentType = "font/woff2"
		case strings.HasSuffix(name, ".ttf"):
			contentType = "font/ttf"
		default:
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "Font not found"})
			return
		}
		fontBytes, err := embeddedFS.ReadFile("assets/fonts/" + name)
		if err != nil {
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "Font not found"})
			return
		}
		w.Header().Set("Content-Type", contentType)
		w.Header().Set("Cache-Control", "public, max-age=31536000, immutable")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write(fontBytes)
	})

	mux.HandleFunc("/api/health", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			w.Header().Set("Allow", "GET")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
			return
		}
		writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
	})

	mux.HandleFunc("/api/meta", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			w.Header().Set("Allow", "GET")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
			return
		}
		meta := store.GetMeta()
		meta.AppVersion = embeddedAppVersion()
		writeJSON(w, http.StatusOK, meta)
	})

	mux.HandleFunc("/api/search", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			w.Header().Set("Allow", "GET")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
			return
		}
		q := r.URL.Query()
		limit := 200
		if lStr := q.Get("limit"); lStr != "" {
			if parsed, err := strconv.Atoi(lStr); err == nil {
				if parsed < 1 {
					limit = 200
				} else if parsed > 5000 {
					limit = 5000
				} else {
					limit = parsed
				}
			}
		}
		includeDisabled := strings.EqualFold(q.Get("include_disabled"), "true") || q.Get("include_disabled") == "1"
		res, err := store.Search(
			q.Get("q"),
			q.Get("dir"),
			q.Get("doc_type"),
			q.Get("pack"),
			q.Get("status"),
			q.Get("tag"),
			includeDisabled,
			limit,
		)
		if err != nil {
			handleStoreError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, res)
	})

	mux.HandleFunc("/api/export", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			w.Header().Set("Allow", "GET")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
			return
		}
		q := r.URL.Query()
		format := strings.ToLower(q.Get("format"))
		if format == "" {
			format = "json"
		}
		packID := q.Get("pack")
		if packID == "" {
			packID = "all"
		}

		switch format {
		case "json":
			data, err := store.ExportJSON(packID)
			if err != nil {
				handleStoreError(w, err)
				return
			}
			w.Header().Set("Content-Disposition", mime.FormatMediaType("attachment", map[string]string{"filename": fmt.Sprintf("lexiseal-%s.json", packID)}))
			writeJSON(w, http.StatusOK, data)
		case "csv":
			csvBytes, err := store.ExportCSV(packID)
			if err != nil {
				handleStoreError(w, err)
				return
			}
			w.Header().Set("Content-Type", "text/csv; charset=utf-8")
			w.Header().Set("Cache-Control", "no-store")
			w.Header().Set("Content-Disposition", mime.FormatMediaType("attachment", map[string]string{"filename": fmt.Sprintf("lexiseal-%s.csv", packID)}))
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write(csvBytes)
		default:
			handleStoreError(w, &ValidationError{Msg: "Export format must be 'json' or 'csv'."})
		}
	})

	mux.HandleFunc("/api/import", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			w.Header().Set("Allow", "POST")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
			return
		}
		raw, err := readLimitedBody(r)
		if err != nil {
			handleStoreError(w, err)
			return
		}
		var req struct {
			Format  string          `json:"format"`
			Mode    string          `json:"mode"`
			PackID  string          `json:"pack_id"`
			Content json.RawMessage `json:"content"`
		}
		if err := json.Unmarshal(raw, &req); err != nil {
			handleStoreError(w, &ValidationError{Msg: fmt.Sprintf("Invalid JSON body: %v", err)})
			return
		}
		if req.Format == "" {
			req.Format = "json"
		}
		if req.Mode == "" {
			req.Mode = "merge"
		}
		if len(req.Content) == 0 {
			handleStoreError(w, &ValidationError{Msg: "Import 'content' must be a string or JSON object."})
			return
		}
		var contentBytes []byte
		if req.Content[0] == '"' {
			var s string
			if err := json.Unmarshal(req.Content, &s); err != nil {
				handleStoreError(w, &ValidationError{Msg: "Invalid string content."})
				return
			}
			contentBytes = []byte(s)
		} else if req.Content[0] == '{' {
			contentBytes = req.Content
		} else {
			handleStoreError(w, &ValidationError{Msg: "Import 'content' must be a string or JSON object."})
			return
		}

		summary, err := store.ImportData(req.Format, contentBytes, req.Mode, req.PackID)
		if err != nil {
			handleStoreError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, summary)
	})

	mux.HandleFunc("/api/defaults/toggle", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			w.Header().Set("Allow", "POST")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
			return
		}
		raw, err := readLimitedBody(r)
		if err != nil {
			handleStoreError(w, err)
			return
		}
		var payload TogglePayload
		if err := json.Unmarshal(raw, &payload); err != nil {
			handleStoreError(w, &ValidationError{Msg: fmt.Sprintf("Invalid JSON body: %v", err)})
			return
		}
		ov, err := store.ToggleDefault(payload)
		if err != nil {
			handleStoreError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, ov)
	})

	mux.HandleFunc("/api/entries", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			w.Header().Set("Allow", "POST")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
			return
		}
		raw, err := readLimitedBody(r)
		if err != nil {
			handleStoreError(w, err)
			return
		}
		var payload EntryPayload
		if err := json.Unmarshal(raw, &payload); err != nil {
			handleStoreError(w, &ValidationError{Msg: fmt.Sprintf("Invalid JSON body: %v", err)})
			return
		}
		created, err := store.CreateEntry(payload)
		if err != nil {
			handleStoreError(w, err)
			return
		}
		writeJSON(w, http.StatusCreated, created)
	})

	mux.HandleFunc("/api/entries/", func(w http.ResponseWriter, r *http.Request) {
		entryID := strings.TrimPrefix(r.URL.Path, "/api/entries/")
		if strings.TrimSpace(entryID) == "" || strings.ContainsAny(entryID, "/\\") || strings.Contains(entryID, "..") {
			handleStoreError(w, &ValidationError{Msg: "Invalid entry id."})
			return
		}
		switch r.Method {
		case http.MethodPut:
			raw, err := readLimitedBody(r)
			if err != nil {
				handleStoreError(w, err)
				return
			}
			var rawMap map[string]json.RawMessage
			if err := json.Unmarshal(raw, &rawMap); err != nil {
				handleStoreError(w, &ValidationError{Msg: fmt.Sprintf("Invalid JSON body: %v", err)})
				return
			}
			updated, err := store.UpdateEntry(entryID, rawMap)
			if err != nil {
				handleStoreError(w, err)
				return
			}
			writeJSON(w, http.StatusOK, updated)
		case http.MethodDelete:
			deleted, err := store.DeleteEntry(entryID)
			if err != nil {
				handleStoreError(w, err)
				return
			}
			writeJSON(w, http.StatusOK, deleted)
		default:
			w.Header().Set("Allow", "PUT, DELETE")
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "Method not allowed"})
		}
	})

	return withLocalSecurity(mux)
}

func isLoopbackHost(hostPort string) bool {
	if hostPort == "" {
		return true
	}
	h := hostPort
	if parsedHost, _, err := net.SplitHostPort(hostPort); err == nil {
		h = parsedHost
	}
	h = strings.ToLower(strings.Trim(h, "[]"))
	return h == "localhost" || h == "127.0.0.1" || h == "::1"
}

func withLocalSecurity(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("X-Frame-Options", "DENY")
		w.Header().Set("Referrer-Policy", "strict-origin-when-cross-origin")
		w.Header().Set("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
		w.Header().Set("Content-Security-Policy", strictCSP)
		if strings.HasPrefix(r.URL.Path, "/api/") {
			if !isLoopbackHost(r.Host) {
				writeJSON(w, http.StatusForbidden, map[string]string{"error": "Forbidden host header."})
				return
			}
			if sfs := strings.ToLower(strings.TrimSpace(r.Header.Get("Sec-Fetch-Site"))); sfs != "" && sfs != "same-origin" && sfs != "none" {
				writeJSON(w, http.StatusForbidden, map[string]string{"error": "Cross-site API requests are forbidden."})
				return
			}
			if origin := strings.TrimSpace(r.Header.Get("Origin")); origin != "" {
				u, err := url.Parse(origin)
				if err != nil || !isLoopbackHost(u.Host) || (r.Host != "" && !strings.EqualFold(u.Host, r.Host)) {
					writeJSON(w, http.StatusForbidden, map[string]string{"error": "Cross-origin API requests are forbidden."})
					return
				}
			}
			if r.Method == http.MethodPost || r.Method == http.MethodPut {
				ct := strings.ToLower(strings.TrimSpace(r.Header.Get("Content-Type")))
				mediaType := strings.TrimSpace(strings.Split(ct, ";")[0])
				if mediaType != "application/json" {
					writeJSON(w, http.StatusUnsupportedMediaType, map[string]string{"error": "Content-Type must be application/json."})
					return
				}
			}
		}
		next.ServeHTTP(w, r)
	})
}

func openBrowser(targetURL string) {
	var cmd *exec.Cmd
	switch runtime.GOOS {
	case "darwin":
		cmd = exec.Command("open", targetURL)
	case "windows":
		cmd = exec.Command("rundll32", "url.dll,FileProtocolHandler", targetURL)
	default:
		cmd = exec.Command("xdg-open", targetURL)
	}
	_ = cmd.Start()
}

func main() {
	host := flag.String("host", "127.0.0.1", "Bind host")
	port := flag.Int("port", 8765, "Bind port")
	dbDirFlag := flag.String("db-dir", "", "Path to db/ directory (auto-seeded if omitted)")
	userDirFlag := flag.String("user-dir", "", "Path to user-data/ directory (defaults to OS config dir or <db-dir>/user-data)")
	noOpen := flag.Bool("no-open", false, "Do not open browser automatically")
	flag.Parse()

	dbDir, err := resolveAndSeedDB(*dbDirFlag)
	if err != nil {
		fmt.Fprintf(os.Stderr, "Failed to initialize database: %v\n", err)
		os.Exit(1)
	}

	userDir, err := resolveUserDir(*dbDirFlag, dbDir, *userDirFlag)
	if err != nil {
		fmt.Fprintf(os.Stderr, "Failed to resolve user-data directory: %v\n", err)
		os.Exit(1)
	}

	store, err := NewDictStore(dbDir, userDir)
	if err != nil {
		fmt.Fprintf(os.Stderr, "Failed to load dictionary store: %v\n", err)
		os.Exit(1)
	}

	addr := net.JoinHostPort(*host, strconv.Itoa(*port))
	ln, err := net.Listen("tcp", addr)
	if err != nil {
		fmt.Fprintf(os.Stderr, "Failed to listen on %s: %v\n", addr, err)
		os.Exit(1)
	}

	srv := &http.Server{
		Handler:           newRouter(store),
		ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout:       30 * time.Second,
		WriteTimeout:      30 * time.Second,
		IdleTimeout:       60 * time.Second,
	}

	urlStr := fmt.Sprintf("http://%s", ln.Addr().String())
	fmt.Printf("LexiSeal running at %s (db: %s)\n", urlStr, dbDir)

	if !*noOpen {
		go func() {
			time.Sleep(150 * time.Millisecond)
			openBrowser(urlStr)
		}()
	}

	sigCh := make(chan os.Signal, 1)
	signal.Notify(sigCh, os.Interrupt, syscall.SIGTERM)
	go func() {
		<-sigCh
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = srv.Shutdown(ctx)
	}()

	if err := srv.Serve(ln); err != nil && !errors.Is(err, http.ErrServerClosed) {
		fmt.Fprintf(os.Stderr, "Server error: %v\n", err)
		os.Exit(1)
	}
}
