package main

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestUnicodeViFoldingAndNFC(t *testing.T) {
	if got := FoldText("Giấy khai sinh"); got != "giay khai sinh" {
		t.Fatalf("FoldText('Giấy khai sinh') = %q", got)
	}
	if got := FoldText("ĐĂNG KÝ LẠI"); got != "dang ky lai" {
		t.Fatalf("FoldText('ĐĂNG KÝ LẠI') = %q", got)
	}
	if got := FoldText("Người   đi  khai sinh"); got != "nguoi di khai sinh" {
		t.Fatalf("FoldText('Người   đi  khai sinh') = %q", got)
	}

	if got := CleanFold(FoldText("(BẢN CHÍNH)")); got != "ban chinh" {
		t.Fatalf("CleanFold('(BẢN CHÍNH)') = %q", got)
	}
	if got := CleanFold(FoldText("People’s Committee")); got != CleanFold(FoldText("People's Committee")) {
		t.Fatalf("expected curly/straight apostrophe parity, got %q", got)
	}
	if got := CleanFold(FoldText("Independence – Freedom – Happiness")); got != CleanFold(FoldText("Independence - Freedom - Happiness")) {
		t.Fatalf("expected en-dash/hyphen parity, got %q", got)
	}

	nfd := "Ho\u0323 va\u0300 te\u0302n Đ\u0061\u0306\u0301ng"
	nfc := NormalizeNFC(nfd)
	if nfc != "Họ và tên Đắng" {
		t.Fatalf("NormalizeNFC(nfd) = %q, want %q", nfc, "Họ và tên Đắng")
	}

	if !HasVietnameseDiacritics("đ") || !HasVietnameseDiacritics("Quê quán") {
		t.Fatal("expected HasVietnameseDiacritics to be true")
	}
	if HasVietnameseDiacritics("Hometown") {
		t.Fatal("expected HasVietnameseDiacritics('Hometown') to be false")
	}
}

func TestAutoSeedingAndStoreParity(t *testing.T) {
	tmpDir := t.TempDir()
	dbDir := filepath.Join(tmpDir, "seeded_db")
	userDir := filepath.Join(tmpDir, "user_data")

	resolved, err := resolveAndSeedDB(dbDir)
	if err != nil {
		t.Fatalf("resolveAndSeedDB failed: %v", err)
	}
	store, err := NewDictStore(resolved, userDir)
	if err != nil {
		t.Fatalf("NewDictStore failed: %v", err)
	}

	meta := store.GetMeta()
	if len(meta.Packs) != 10 {
		t.Fatalf("expected 10 seeded packs, got %d", len(meta.Packs))
	}
	if meta.TotalEntries < 836 {
		t.Fatalf("expected >= 836 seeded entries, got %d", meta.TotalEntries)
	}
	if len(meta.Tags) == 0 {
		t.Fatal("expected non-empty meta.Tags")
	}
	if meta.Storage.Mode != "local-server" || meta.Storage.OSPaths.Windows == "" || meta.Storage.OSPaths.MacOS == "" || meta.Storage.OSPaths.Linux == "" {
		t.Fatalf("missing storage.os_paths in meta: %+v", meta.Storage)
	}

	resVI, err := store.Search("giay khai sinh", "vi-en", "", "", "", "", false, 50)
	if err != nil || resVI.Total == 0 {
		t.Fatalf("expected VI->EN results for 'giay khai sinh', got total=%d err=%v", resVI.Total, err)
	}

	resEN, err := store.Search("RE-REGISTRATION", "vi-en", "", "", "", "", false, 50)
	if err != nil || resEN.Total != 0 {
		t.Fatalf("expected 0 results for English term in vi-en mode, got %d", resEN.Total)
	}

	resEN2, err := store.Search("RE-REGISTRATION", "en-vi", "", "", "", "", false, 50)
	if err != nil || resEN2.Total == 0 || resEN2.Results[0].MatchedSide != "en" {
		t.Fatalf("expected EN->VI match for RE-REGISTRATION, got %+v", resEN2)
	}

	resQ, err := store.Search("Quê quán", "auto", "", "", "", "", false, 50)
	if err != nil || resQ.Total < 2 {
		t.Fatalf("expected >=2 variants for Quê quán, got %d", resQ.Total)
	}
	if resQ.Results[0].Status != "definitive" {
		t.Fatalf("expected definitive variant first, got %q", resQ.Results[0].Status)
	}

	// Punctuation-tolerant exact match: "BAN CHINH" -> "(BẢN CHÍNH)"
	resBC, err := store.Search("BAN CHINH", "vi-en", "", "", "", "", false, 20)
	if err != nil || resBC.Total == 0 || resBC.Results[0].MatchType != "exact" {
		t.Fatalf("expected exact match for 'BAN CHINH', got %+v", resBC)
	}
}

func TestLayeredStorageImmutableDefaultsAndRoundTrip(t *testing.T) {
	tmpDir := t.TempDir()
	dbDir, err := resolveAndSeedDB(filepath.Join(tmpDir, "db"))
	if err != nil {
		t.Fatalf("seed failed: %v", err)
	}
	userDir := filepath.Join(tmpDir, "user-data")
	store, err := NewDictStore(dbDir, userDir)
	if err != nil {
		t.Fatalf("NewDictStore failed: %v", err)
	}

	// Path traversal & Windows reserved filename checks
	for _, bad := range []string{"../evil", "../../etc/passwd", "packs/evil", "BadUpper", "", "a/b", "con", "nul", "com1", "lpt9"} {
		if _, err := store.ValidatePackID(bad); err == nil {
			t.Fatalf("expected ValidatePackID(%q) to fail", bad)
		}
	}

	// Repo default entries are immutable via UpdateEntry / DeleteEntry
	resSeed, _ := store.Search("Quê quán", "vi-en", "", "", "", "", false, 5)
	repoID := resSeed.Results[0].ID
	repoVI := resSeed.Results[0].VI
	repoEN := resSeed.Results[0].EN
	if _, err := store.UpdateEntry(repoID, map[string]json.RawMessage{"en": json.RawMessage(`"Hacked"`)}); err == nil {
		t.Fatal("expected UpdateEntry on repo_default to fail")
	}
	if _, err := store.DeleteEntry(repoID); err == nil {
		t.Fatal("expected DeleteEntry on repo_default to fail")
	}

	// Dedup check: creating exact (vi, en) of active repo_default returns ConflictError
	if _, err := store.CreateEntry(EntryPayload{VI: repoVI, EN: repoEN}); err == nil {
		t.Fatal("expected ConflictError when creating duplicate of active repo_default")
	}

	// Toggle repo_default entry off -> overrides.json persists, include_disabled controls visibility
	ov, err := store.ToggleDefault(TogglePayload{EntryID: repoID, Disabled: true})
	if err != nil || len(ov.DisabledDefaults) != 1 {
		t.Fatalf("ToggleDefault failed: ov=%+v err=%v", ov, err)
	}
	if _, err := os.Stat(filepath.Join(userDir, "overrides.json")); err != nil {
		t.Fatalf("expected overrides.json in userDir: %v", err)
	}
	resHidden, _ := store.Search("Quê quán", "vi-en", "", "", "", "", false, 50)
	for _, r := range resHidden.Results {
		if r.ID == repoID {
			t.Fatalf("expected toggled entry %q to be hidden when include_disabled=false", repoID)
		}
	}
	resShown, _ := store.Search("Quê quán", "vi-en", "", "", "", "", true, 50)
	foundDisabled := false
	for _, r := range resShown.Results {
		if r.ID == repoID && r.Disabled {
			foundDisabled = true
		}
	}
	if !foundDisabled {
		t.Fatalf("expected toggled entry %q to appear with disabled=true when include_disabled=true", repoID)
	}

	// Creating an entry targeting a repo_default pack routes to user_custom inside userDir
	created, err := store.CreateEntry(EntryPayload{
		PackID:      "birth_certificates",
		VI:          "Giâ\u0301y xa\u0301c nhâ\u0323n",
		EN:          "Confirmation Certificate",
		DocTypes:    []string{"BC"},
		FormVariant: "Test",
		DocYear:     "2024",
		FormCode:    "Mâ\u0303u 01-TT",
		Status:      "session_verified",
	})
	if err != nil {
		t.Fatalf("CreateEntry failed: %v", err)
	}
	if created.PackID != DefaultUserPackID || created.Origin != OriginUser {
		t.Fatalf("expected routing to user_custom with origin=user, got pack=%q origin=%q", created.PackID, created.Origin)
	}
	if created.VI != "Giấy xác nhận" || created.DocYear != "2024" || created.FormCode != "Mẫu 01-TT" {
		t.Fatalf("unexpected NFC/provenance fields: %+v", created)
	}

	// Update & move to custom user pack
	updated, err := store.UpdateEntry(created.ID, map[string]json.RawMessage{
		"pack_id":   json.RawMessage(`"my_custom_pack"`),
		"en":        json.RawMessage(`"Updated Confirmation"`),
		"doc_year":  json.RawMessage(`"2025"`),
		"form_code": json.RawMessage(`"Mẫu 02-TT"`),
	})
	if err != nil {
		t.Fatalf("UpdateEntry failed: %v", err)
	}
	if updated.PackID != "my_custom_pack" || updated.EN != "Updated Confirmation" {
		t.Fatalf("unexpected updated entry: %+v", updated)
	}

	// Reload from disk to verify atomic persistence in userDir
	reloaded, err := NewDictStore(dbDir, userDir)
	if err != nil {
		t.Fatalf("reload failed: %v", err)
	}
	found, err := reloaded.Search("Updated Confirmation", "en-vi", "", "", "", "", false, 10)
	if err != nil || found.Total != 1 {
		t.Fatalf("expected persisted updated entry after reload, got %+v", found)
	}

	// Corrupted overrides.json recovery
	if err := os.WriteFile(filepath.Join(userDir, "overrides.json"), []byte("{not-valid-json"), 0o644); err != nil {
		t.Fatal(err)
	}
	recovered, err := NewDictStore(dbDir, userDir)
	if err != nil {
		t.Fatalf("expected graceful recovery on corrupted overrides.json, got %v", err)
	}
	if len(recovered.GetMeta().DisabledDefaults) != 0 {
		t.Fatal("expected empty disabled_defaults after corrupted overrides.json recovery")
	}

	// Export pack=user JSON & CSV
	userJSON, err := reloaded.ExportJSON("user")
	if err != nil {
		t.Fatalf("ExportJSON('user') failed: %v", err)
	}
	userBundle, _ := json.Marshal(userJSON)
	if !strings.Contains(string(userBundle), "Updated Confirmation") || !strings.Contains(string(userBundle), repoID) {
		t.Fatalf("expected user packs + overrides in pack=user export: %s", string(userBundle))
	}
	userCSV, err := reloaded.ExportCSV("user")
	if err != nil || !bytes.HasPrefix(userCSV, []byte{0xEF, 0xBB, 0xBF}) {
		t.Fatalf("ExportCSV('user') failed: %v", err)
	}

	// Delete user entry
	if _, err := reloaded.DeleteEntry(created.ID); err != nil {
		t.Fatalf("DeleteEntry failed: %v", err)
	}

	// CSV BOM export & import round-trip (all)
	csvBytes, err := reloaded.ExportCSV("birth_certificates")
	if err != nil || !bytes.HasPrefix(csvBytes, []byte{0xEF, 0xBB, 0xBF}) {
		t.Fatalf("ExportCSV failed: %v", err)
	}
	r := csv.NewReader(bytes.NewReader(bytes.TrimPrefix(csvBytes, []byte{0xEF, 0xBB, 0xBF})))
	rows, err := r.ReadAll()
	if err != nil || len(rows) < 2 {
		t.Fatalf("CSV parse failed: %v", err)
	}

	customCSV := "\xEF\xBB\xBFid,pack_id,vi,en,doc_types,form_variant,doc_year,form_code,direction_origin,status,notes,source\r\n" +
		"custom-1,custom_pack,\"Giấy mới\",\"New Document\",\"CUSTOM|DOC\",2026,2026,\"Mẫu 01\",vi->en,session_verified,\"Ghi chú\",test\r\n"
	summary, err := reloaded.ImportData("csv", []byte(customCSV), "merge", "")
	if err != nil || summary.Added != 1 {
		t.Fatalf("CSV ImportData failed: summary=%+v err=%v", summary, err)
	}

	// Backwards-compatible CSV import without doc_year/form_code columns
	legacyCSV := "id,pack_id,vi,en,doc_types,form_variant,direction_origin,status,notes,source\r\n" +
		"custom-legacy,custom_pack,\"Giấy cũ\",\"Legacy Document\",\"CUSTOM\",2008,vi->en,corpus,\"\",legacy\r\n"
	summaryLegacy, err := reloaded.ImportData("csv", []byte(legacyCSV), "merge", "")
	if err != nil || summaryLegacy.Added != 1 {
		t.Fatalf("Legacy CSV ImportData failed: summary=%+v err=%v", summaryLegacy, err)
	}
}

func TestHTTPEndpoints(t *testing.T) {
	tmpDir := t.TempDir()
	dbDir, err := resolveAndSeedDB(filepath.Join(tmpDir, "db"))
	if err != nil {
		t.Fatalf("seed failed: %v", err)
	}
	store, err := NewDictStore(dbDir, filepath.Join(tmpDir, "user-data"))
	if err != nil {
		t.Fatalf("NewDictStore failed: %v", err)
	}
	ts := httptest.NewServer(newRouter(store))
	defer ts.Close()

	resp, err := http.Get(ts.URL + "/")
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("GET / failed: resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	resp, err = http.Get(ts.URL + "/assets/logo.svg")
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("GET /assets/logo.svg failed: resp=%v err=%v", resp, err)
	}
	if ct := resp.Header.Get("Content-Type"); !strings.Contains(ct, "image/svg+xml") {
		t.Fatalf("expected image/svg+xml content-type, got %q", ct)
	}
	svgBytes, _ := io.ReadAll(resp.Body)
	_ = resp.Body.Close()
	if !strings.Contains(string(svgBytes), "<svg") {
		t.Fatal("expected <svg in /assets/logo.svg response")
	}

	// Bundled Be Vietnam Pro font serving & security checks
	resp, err = http.Get(ts.URL + "/assets/fonts/BeVietnamPro-Regular.woff2")
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("GET /assets/fonts/BeVietnamPro-Regular.woff2 failed: resp=%v err=%v", resp, err)
	}
	if ct := resp.Header.Get("Content-Type"); ct != "font/woff2" {
		t.Fatalf("expected font/woff2 content-type, got %q", ct)
	}
	if cc := resp.Header.Get("Cache-Control"); !strings.Contains(cc, "immutable") {
		t.Fatalf("expected immutable cache-control, got %q", cc)
	}
	fontBytes, _ := io.ReadAll(resp.Body)
	_ = resp.Body.Close()
	if len(fontBytes) < 1000 || string(fontBytes[:4]) != "wOF2" {
		t.Fatalf("expected valid woff2 body, got %d bytes", len(fontBytes))
	}

	for _, badFontPath := range []string{"/assets/fonts/OFL.txt", "/assets/fonts/..%2Flogo.svg", "/assets/fonts/"} {
		resp, err = http.Get(ts.URL + badFontPath)
		if err != nil || resp.StatusCode != http.StatusNotFound {
			t.Fatalf("expected 404 on %s, got resp=%v err=%v", badFontPath, resp, err)
		}
		_ = resp.Body.Close()
	}

	reqPostFont, _ := http.NewRequest(http.MethodPost, ts.URL+"/assets/fonts/BeVietnamPro-Regular.woff2", nil)
	resp, err = http.DefaultClient.Do(reqPostFont)
	if err != nil || resp.StatusCode != http.StatusMethodNotAllowed || resp.Header.Get("Allow") != "GET" {
		t.Fatalf("expected 405 with Allow: GET on POST font, got resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	resp, err = http.Get(ts.URL + "/api/meta")
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("GET /api/meta failed: %v", err)
	}
	var meta MetaResponse
	_ = json.NewDecoder(resp.Body).Decode(&meta)
	_ = resp.Body.Close()
	if len(meta.Packs) != 10 || meta.TotalEntries < 836 || meta.Storage.OSPaths.Linux == "" {
		t.Fatalf("unexpected meta: %+v", meta)
	}

	// Toggle default via HTTP (404 on fake ID, 200 on valid)
	resp, err = http.Post(ts.URL+"/api/defaults/toggle", "application/json", strings.NewReader(`{"entry_id":"nonexistent-id-999","disabled":true}`))
	if err != nil || resp.StatusCode != http.StatusNotFound {
		t.Fatalf("expected 404 on fake entry_id toggle, got resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	resp, err = http.Post(ts.URL+"/api/defaults/toggle", "application/json", strings.NewReader(`{"pack_id":"police_checks","disabled":true}`))
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("POST /api/defaults/toggle failed: resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	// 405 Method Not Allowed with Allow header
	for _, ep := range []string{"/api/meta", "/api/entries", "/api/defaults/toggle", "/api/export"} {
		reqPatch, _ := http.NewRequest(http.MethodPatch, ts.URL+ep, nil)
		resp, err = http.DefaultClient.Do(reqPatch)
		if err != nil || resp.StatusCode != http.StatusMethodNotAllowed || resp.Header.Get("Allow") == "" {
			t.Fatalf("expected 405 with Allow header on PATCH %s, got resp=%v err=%v", ep, resp, err)
		}
		_ = resp.Body.Close()
	}

	resp, err = http.Post(ts.URL+"/api/defaults/toggle", "application/json", strings.NewReader(`{"reset_all":true}`))
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("POST /api/defaults/toggle reset_all failed: resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	// POST -> PUT -> DELETE via HTTP
	createBody := `{"pack_id":"birth_certificates","vi":"Mục thử nghiệm","en":"Test Entry","status":"session_verified"}`
	resp, err = http.Post(ts.URL+"/api/entries", "application/json", strings.NewReader(createBody))
	if err != nil || resp.StatusCode != http.StatusCreated {
		t.Fatalf("POST /api/entries failed: resp=%v err=%v", resp, err)
	}
	var created SearchResult
	_ = json.NewDecoder(resp.Body).Decode(&created)
	_ = resp.Body.Close()

	reqPut, _ := http.NewRequest(http.MethodPut, ts.URL+"/api/entries/"+url.PathEscape(created.ID), strings.NewReader(`{"en":"Test Entry Updated"}`))
	reqPut.Header.Set("Content-Type", "application/json")
	resp, err = http.DefaultClient.Do(reqPut)
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("PUT /api/entries failed: resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	reqDel, _ := http.NewRequest(http.MethodDelete, ts.URL+"/api/entries/"+url.PathEscape(created.ID), nil)
	resp, err = http.DefaultClient.Do(reqDel)
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("DELETE /api/entries failed: resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	resp, err = http.Get(ts.URL + "/api/export?format=json&pack=../../etc")
	if err != nil || resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("expected 400 on path traversal, got resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	// CSRF / DNS rebinding / Content-Type guards
	reqBadHost, _ := http.NewRequest(http.MethodGet, ts.URL+"/api/meta", nil)
	reqBadHost.Host = "evil.example.com:8765"
	resp, err = http.DefaultClient.Do(reqBadHost)
	if err != nil || resp.StatusCode != http.StatusForbidden {
		t.Fatalf("expected 403 on non-loopback Host header, got resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	reqCrossSite, _ := http.NewRequest(http.MethodPost, ts.URL+"/api/entries", strings.NewReader(`{"vi":"a","en":"b"}`))
	reqCrossSite.Header.Set("Content-Type", "application/json")
	reqCrossSite.Header.Set("Sec-Fetch-Site", "cross-site")
	resp, err = http.DefaultClient.Do(reqCrossSite)
	if err != nil || resp.StatusCode != http.StatusForbidden {
		t.Fatalf("expected 403 on cross-site Sec-Fetch-Site, got resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	reqBadOrigin, _ := http.NewRequest(http.MethodPost, ts.URL+"/api/entries", strings.NewReader(`{"vi":"a","en":"b"}`))
	reqBadOrigin.Header.Set("Content-Type", "application/json")
	reqBadOrigin.Header.Set("Origin", "https://evil.example.com")
	resp, err = http.DefaultClient.Do(reqBadOrigin)
	if err != nil || resp.StatusCode != http.StatusForbidden {
		t.Fatalf("expected 403 on cross-origin Origin, got resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	reqPlainCT, _ := http.NewRequest(http.MethodPost, ts.URL+"/api/entries", strings.NewReader(`{"vi":"a","en":"b"}`))
	reqPlainCT.Header.Set("Content-Type", "text/plain")
	resp, err = http.DefaultClient.Do(reqPlainCT)
	if err != nil || resp.StatusCode != http.StatusUnsupportedMediaType {
		t.Fatalf("expected 415 on text/plain POST, got resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	// Percent sign in entry ID must round-trip cleanly through PUT & DELETE (no double PathUnescape)
	pctCreate := `{"id":"tax-10%","pack_id":"user_custom","vi":"Thuế 10%","en":"Tax 10%","status":"session_verified"}`
	resp, err = http.Post(ts.URL+"/api/entries", "application/json", strings.NewReader(pctCreate))
	if err != nil || resp.StatusCode != http.StatusCreated {
		t.Fatalf("POST percent ID failed: resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	reqPctPut, _ := http.NewRequest(http.MethodPut, ts.URL+"/api/entries/"+url.PathEscape("tax-10%"), strings.NewReader(`{"en":"VAT 10%"}`))
	reqPctPut.Header.Set("Content-Type", "application/json")
	resp, err = http.DefaultClient.Do(reqPctPut)
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("PUT percent ID failed: resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	reqPctDel, _ := http.NewRequest(http.MethodDelete, ts.URL+"/api/entries/"+url.PathEscape("tax-10%"), nil)
	resp, err = http.DefaultClient.Do(reqPctDel)
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("DELETE percent ID failed: resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()

	// '..' in entry ID must be rejected on create (aligned with PUT/DELETE)
	resp, err = http.Post(ts.URL+"/api/entries", "application/json", strings.NewReader(`{"id":"bad..id","vi":"X","en":"Y"}`))
	if err != nil || resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("expected 400 on '..' entry id create, got resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()
}

func TestAuditRegressionEdgeCases(t *testing.T) {
	// Bug #3: Standard Unicode NFD (dot-below U+0323 before circumflex/breve U+0302/U+0306)
	nfdCases := [][2]string{
		{"Vie\u0323\u0302t Nam", "Việt Nam"},
		{"LA\u0323\u0302P", "LẬP"},
		{"ca\u0323\u0306p", "cặp"},
		{"bo\u0323\u0302", "bộ"},
		{"MO\u0323\u0302T", "MỘT"},
	}
	for _, tc := range nfdCases {
		if got := NormalizeNFC(tc[0]); got != tc[1] {
			t.Fatalf("NormalizeNFC(%q) = %q, want %q", tc[0], got, tc[1])
		}
	}

	// Bug #12: NormalizeTags parity with Python (non-alnum -> '-')
	tags := NormalizeTags([]string{"civil/status", "--foo_bar--", "Bản chính (2026)"})
	wantTags := []string{"civil-status", "foo-bar", "ban-chinh-2026"}
	if strings.Join(tags, ",") != strings.Join(wantTags, ",") {
		t.Fatalf("NormalizeTags = %v, want %v", tags, wantTags)
	}

	tmpDir := t.TempDir()
	dbDir, err := resolveAndSeedDB(filepath.Join(tmpDir, "db"))
	if err != nil {
		t.Fatalf("seed failed: %v", err)
	}
	store, err := NewDictStore(dbDir, filepath.Join(tmpDir, "user-data"))
	if err != nil {
		t.Fatalf("NewDictStore failed: %v", err)
	}

	// Bug #16: Reserved pack IDs 'all' and 'user' rejected
	for _, badPack := range []string{"all", "user"} {
		if _, err := store.CreateEntry(EntryPayload{PackID: badPack, VI: "Thử " + badPack, EN: "Test " + badPack}); err == nil {
			t.Fatalf("expected error creating entry in reserved pack %q", badPack)
		}
	}

	// Bug #11: UpdateEntry must not create phantom pack or ignore bad JSON field types
	created, err := store.CreateEntry(EntryPayload{PackID: "user_custom", VI: "Mục gốc", EN: "Root Entry", Status: "corpus"})
	if err != nil {
		t.Fatalf("CreateEntry failed: %v", err)
	}
	if _, err := store.UpdateEntry(created.ID, map[string]json.RawMessage{
		"pack_id": json.RawMessage(`"ghost_pack"`),
		"vi":      json.RawMessage(`""`),
	}); err == nil {
		t.Fatal("expected ValidationError on empty vi")
	}
	for _, pm := range store.GetMeta().Packs {
		if pm.ID == "ghost_pack" {
			t.Fatal("phantom pack 'ghost_pack' leaked after failed UpdateEntry")
		}
	}
	if _, err := store.UpdateEntry(created.ID, map[string]json.RawMessage{
		"status": json.RawMessage(`123`),
	}); err == nil {
		t.Fatal("expected ValidationError on numeric status in UpdateEntry")
	}

	// Bug #2: Atomic ImportData rollback on replace-mode error
	badReplaceBundle := `{"packs":[{"pack_id":"user_custom","entries":[{"id":"ok-1","vi":"Hợp lệ","en":"Valid"},{"id":"bad-2","vi":"","en":"Missing VI"}]}]}`
	if _, err := store.ImportData("json", []byte(badReplaceBundle), "replace", ""); err == nil {
		t.Fatal("expected ImportData error on empty vi")
	}
	if _, ok := store.entriesByID[created.ID]; !ok {
		t.Fatal("existing user_custom entry was wiped despite failed replace import")
	}

	// Bug #5 / #14: Duplicate pack_id in JSON bundle accumulates both packs
	dupBundle := `{"packs":[{"pack_id":"multi_p","entries":[{"id":"mp-1","vi":"Một","en":"One"}]},{"pack_id":"multi_p","entries":[{"id":"mp-2","vi":"Hai","en":"Two"}]}]}`
	sum, err := store.ImportData("json", []byte(dupBundle), "merge", "")
	if err != nil || sum.Added != 2 {
		t.Fatalf("expected 2 entries from duplicate pack_id bundle, got sum=%+v err=%v", sum, err)
	}

	// Bug #9: Re-importing same entry with occurrences must not duplicate occurrences
	occBundle := `{"packs":[{"pack_id":"multi_p","entries":[{"id":"mp-1","vi":"Một","en":"One","occurrences":[{"doc_types":["BC"],"status":"corpus","doc_year":"2026"}]}]}]}`
	if _, err := store.ImportData("json", []byte(occBundle), "merge", ""); err != nil {
		t.Fatalf("first occ import failed: %v", err)
	}
	if _, err := store.ImportData("json", []byte(occBundle), "merge", ""); err != nil {
		t.Fatalf("second occ import failed: %v", err)
	}
	if got := len(store.entriesByID["mp-1"].entry.Occurrences); got != 1 {
		t.Fatalf("expected 1 deduplicated occurrence, got %d", got)
	}

	// Bug #15: CSV formula neutralization & comma-in-doc_type round-trip
	if _, err := store.CreateEntry(EntryPayload{
		ID:       "csv-edge",
		PackID:   "user_custom",
		VI:       "=HYPERLINK(\"http://evil\")",
		EN:       "Formula Test",
		DocTypes: []string{"Form A, B"},
	}); err != nil {
		t.Fatalf("CreateEntry csv-edge failed: %v", err)
	}
	csvBytes, err := store.ExportCSV("user_custom")
	if err != nil {
		t.Fatalf("ExportCSV failed: %v", err)
	}
	if !strings.Contains(string(csvBytes), "'=HYPERLINK") {
		t.Fatalf("expected formula-neutralized CSV cell, got: %s", string(csvBytes))
	}
	// Comma inside single doc_type should survive CSV import without splitting on ','
	csvComma := "id,pack_id,vi,en,doc_types\r\ncsv-comma,multi_p,\"Mục dấu phẩy\",\"Comma Item\",\"Form A, B\"\r\n"
	if _, err := store.ImportData("csv", []byte(csvComma), "merge", ""); err != nil {
		t.Fatalf("CSV comma doc_type import failed: %v", err)
	}
	dts := store.entriesByID["csv-comma"].entry.DocTypes
	if len(dts) != 1 || dts[0] != "Form A, B" {
		t.Fatalf("expected single doc_type 'Form A, B', got %v", dts)
	}

	// Bug #11 (Go low): diacriticsInQ must not downgrade a higher-tier EN exact match to VI substring match
	if _, err := store.CreateEntry(EntryPayload{
		ID:     "en-exact-diac",
		PackID: "user_custom",
		VI:     "cửa hàng café lớn",
		EN:     "café",
	}); err != nil {
		t.Fatalf("CreateEntry en-exact-diac failed: %v", err)
	}
	resDiac, err := store.Search("café", "auto", "", "user_custom", "", "", false, 10)
	if err != nil || resDiac.Total == 0 || resDiac.Results[0].MatchedSide != "en" {
		t.Fatalf("expected EN exact match to beat VI substring match, got %+v err=%v", resDiac, err)
	}

	// L1: ID-matched merge updates non-empty vi/en/notes/doc_year while preserving existing non-empty fields when incoming is empty
	updateBundle := `{"pack_id":"multi_p","entries":[{"id":"mp-1","vi":"Một mới","en":"One updated","notes":"Ghi chú mới","doc_year":"2026"}]}`
	if _, err := store.ImportData("json", []byte(updateBundle), "merge", ""); err != nil {
		t.Fatalf("L1 ID-matched merge update failed: %v", err)
	}
	gotMP1 := store.entriesByID["mp-1"].entry
	if gotMP1.VI != "Một mới" || gotMP1.EN != "One updated" || gotMP1.Notes != "Ghi chú mới" || gotMP1.DocYear != "2026" {
		t.Fatalf("L1 merge did not update fields: %+v", gotMP1)
	}
	// Empty notes on subsequent merge must not clobber existing notes
	keepBundle := `{"pack_id":"multi_p","entries":[{"id":"mp-1","vi":"Một mới","en":"One updated","notes":""}]}`
	if _, err := store.ImportData("json", []byte(keepBundle), "merge", ""); err != nil {
		t.Fatalf("L1 preserve notes merge failed: %v", err)
	}
	if store.entriesByID["mp-1"].entry.Notes != "Ghi chú mới" {
		t.Fatalf("L1 merge clobbered notes with empty string: %q", store.entriesByID["mp-1"].entry.Notes)
	}

	// L3: CSV Export -> Import round-trip restores leading = + - @ without stray apostrophe
	roundTripBytes, err := store.ExportCSV("user_custom")
	if err != nil {
		t.Fatalf("ExportCSV round-trip failed: %v", err)
	}
	if _, err := store.ImportData("csv", roundTripBytes, "replace", "user_custom"); err != nil {
		t.Fatalf("ImportData CSV round-trip failed: %v", err)
	}
	if got := store.entriesByID["csv-edge"].entry.VI; got != `=HYPERLINK("http://evil")` {
		t.Fatalf("L3 CSV round-trip corrupted leading '=': got %q", got)
	}
}

func TestGoldenVectorsAndSecurityHeaders(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("tests", "golden_vectors.json"))
	if err != nil {
		t.Fatalf("failed reading tests/golden_vectors.json: %v", err)
	}
	var gv struct {
		FoldCases []struct {
			Input         string `json:"input"`
			ExpectedFold  string `json:"expected_fold"`
			ExpectedClean string `json:"expected_clean"`
		} `json:"fold_cases"`
		TagCases []struct {
			Input    []string `json:"input"`
			Expected []string `json:"expected"`
		} `json:"tag_cases"`
		CSVCases []struct {
			Raw     string `json:"raw"`
			Escaped string `json:"escaped"`
		} `json:"csv_roundtrip_cases"`
		ImportRestoreCases []struct {
			Name      string `json:"name"`
			RepoEntry struct {
				ID     string `json:"id"`
				PackID string `json:"pack_id"`
				VI     string `json:"vi"`
				EN     string `json:"en"`
			} `json:"repo_entry"`
			BackupBundle       json.RawMessage `json:"backup_bundle"`
			ExpectedAdded      int             `json:"expected_added"`
			ExpectedSkipped    int             `json:"expected_skipped"`
			FollowupMerge      json.RawMessage `json:"followup_merge"`
			ExpectedAfterMerge *struct {
				ID      string `json:"id"`
				VI      string `json:"vi"`
				EN      string `json:"en"`
				Notes   string `json:"notes"`
				DocYear string `json:"doc_year"`
			} `json:"expected_after_merge"`
		} `json:"import_restore_cases"`
	}
	if err := json.Unmarshal(raw, &gv); err != nil {
		t.Fatalf("failed parsing golden_vectors.json: %v", err)
	}
	for _, c := range gv.FoldCases {
		if got := FoldText(c.Input); got != c.ExpectedFold {
			t.Fatalf("FoldText(%q) = %q, want %q", c.Input, got, c.ExpectedFold)
		}
		if got := CleanFold(FoldText(c.Input)); got != c.ExpectedClean {
			t.Fatalf("CleanFold(%q) = %q, want %q", c.Input, got, c.ExpectedClean)
		}
	}
	for _, c := range gv.TagCases {
		got := NormalizeTags(c.Input)
		if len(got) != len(c.Expected) {
			t.Fatalf("NormalizeTags(%v) = %v, want %v", c.Input, got, c.Expected)
		}
		for i := range got {
			if got[i] != c.Expected[i] {
				t.Fatalf("NormalizeTags[%d] = %q, want %q", i, got[i], c.Expected[i])
			}
		}
	}
	for _, c := range gv.CSVCases {
		esc := csvSafeCell(c.Raw)
		if esc != c.Escaped {
			t.Fatalf("csvSafeCell(%q) = %q, want %q", c.Raw, esc, c.Escaped)
		}
		if back := csvUnescapeCell(esc); back != c.Raw {
			t.Fatalf("csvUnescapeCell(%q) = %q, want %q", esc, back, c.Raw)
		}
	}

	// Verify import_restore_cases (overrides staged before pack import loop)
	for _, rc := range gv.ImportRestoreCases {
		rTmp := t.TempDir()
		rDB := filepath.Join(rTmp, "db")
		rUser := filepath.Join(rTmp, "user-data")
		if err := os.MkdirAll(filepath.Join(rDB, "packs"), 0o755); err != nil {
			t.Fatalf("%s: mkdir failed: %v", rc.Name, err)
		}
		manifestRaw, _ := json.Marshal(map[string]any{
			"schema_version": "2.0",
			"packs":          []map[string]any{{"id": rc.RepoEntry.PackID, "name": rc.RepoEntry.PackID, "file": "packs/" + rc.RepoEntry.PackID + ".json"}},
		})
		packRaw, _ := json.Marshal(map[string]any{
			"pack_id": rc.RepoEntry.PackID,
			"name":    rc.RepoEntry.PackID,
			"entries": []map[string]any{{"id": rc.RepoEntry.ID, "vi": rc.RepoEntry.VI, "en": rc.RepoEntry.EN, "status": "definitive"}},
		})
		_ = os.WriteFile(filepath.Join(rDB, "manifest.json"), manifestRaw, 0o644)
		_ = os.WriteFile(filepath.Join(rDB, "packs", rc.RepoEntry.PackID+".json"), packRaw, 0o644)

		rStore, err := NewDictStore(rDB, rUser)
		if err != nil {
			t.Fatalf("%s: NewDictStore failed: %v", rc.Name, err)
		}
		sum, err := rStore.ImportData("json", rc.BackupBundle, "merge", "")
		if err != nil {
			t.Fatalf("%s: ImportData backup failed: %v", rc.Name, err)
		}
		if sum.Added != rc.ExpectedAdded || sum.Skipped != rc.ExpectedSkipped {
			t.Fatalf("%s: got added=%d skipped=%d, want added=%d skipped=%d", rc.Name, sum.Added, sum.Skipped, rc.ExpectedAdded, rc.ExpectedSkipped)
		}
		if len(rc.FollowupMerge) > 0 && rc.ExpectedAfterMerge != nil {
			if _, err := rStore.ImportData("json", rc.FollowupMerge, "merge", ""); err != nil {
				t.Fatalf("%s: followup merge failed: %v", rc.Name, err)
			}
			got := rStore.entriesByID[rc.ExpectedAfterMerge.ID].entry
			if got.VI != rc.ExpectedAfterMerge.VI || got.EN != rc.ExpectedAfterMerge.EN || got.Notes != rc.ExpectedAfterMerge.Notes || got.DocYear != rc.ExpectedAfterMerge.DocYear {
				t.Fatalf("%s: after merge got %+v, want %+v", rc.Name, got, *rc.ExpectedAfterMerge)
			}
		}
	}

	// Verify S1 security headers & /static/ assets on router
	tmpDir := t.TempDir()
	dbDir := filepath.Join(tmpDir, "db")
	userDir := filepath.Join(tmpDir, "user-data")
	if err := seedDBFromEmbed(dbDir); err != nil {
		t.Fatalf("seedDBFromEmbed failed: %v", err)
	}
	store, err := NewDictStore(dbDir, userDir)
	if err != nil {
		t.Fatalf("NewDictStore failed: %v", err)
	}
	ts := httptest.NewServer(newRouter(store))
	defer ts.Close()

	for _, p := range []string{"/", "/static/styles.css", "/static/app.js", "/og-preview.jpg"} {
		resp, err := http.Get(ts.URL + p)
		if err != nil {
			t.Fatalf("GET %s failed: %v", p, err)
		}
		bodyBytes, _ := io.ReadAll(resp.Body)
		_ = resp.Body.Close()
		if resp.StatusCode != http.StatusOK {
			t.Fatalf("GET %s status = %d, want 200", p, resp.StatusCode)
		}
		if p == "/og-preview.jpg" {
			if resp.Header.Get("Content-Type") != "image/jpeg" {
				t.Fatalf("GET %s Content-Type = %q, want image/jpeg", p, resp.Header.Get("Content-Type"))
			}
			if resp.Header.Get("Cache-Control") != "public, max-age=86400" {
				t.Fatalf("GET %s Cache-Control = %q, want public, max-age=86400", p, resp.Header.Get("Cache-Control"))
			}
			if len(bodyBytes) < 100 || len(bodyBytes) >= 250*1024 || bodyBytes[0] != 0xFF || bodyBytes[1] != 0xD8 {
				t.Fatalf("GET %s invalid JPEG payload (len=%d)", p, len(bodyBytes))
			}
		}
		if resp.Header.Get("X-Content-Type-Options") != "nosniff" {
			t.Fatalf("GET %s missing X-Content-Type-Options", p)
		}
		if resp.Header.Get("X-Frame-Options") != "DENY" {
			t.Fatalf("GET %s missing X-Frame-Options", p)
		}
		csp := resp.Header.Get("Content-Security-Policy")
		if !strings.Contains(csp, "script-src 'self'") || strings.Contains(csp, "unsafe-inline") {
			t.Fatalf("GET %s unexpected CSP: %q", p, csp)
		}
	}
}
