package main

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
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

	// NFD -> NFC composition (both standard and reversed mark order)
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

	resolved, err := resolveAndSeedDB(dbDir)
	if err != nil {
		t.Fatalf("resolveAndSeedDB failed: %v", err)
	}
	store, err := NewDictStore(resolved)
	if err != nil {
		t.Fatalf("NewDictStore failed: %v", err)
	}

	meta := store.GetMeta()
	if len(meta.Packs) != 7 {
		t.Fatalf("expected 7 seeded packs, got %d", len(meta.Packs))
	}
	if meta.TotalEntries < 427 {
		t.Fatalf("expected >= 427 seeded entries, got %d", meta.TotalEntries)
	}

	// 2-way search & diacritic folding
	resVI, err := store.Search("giay khai sinh", "vi-en", "", "", "", 50)
	if err != nil || resVI.Total == 0 {
		t.Fatalf("expected VI->EN results for 'giay khai sinh', got total=%d err=%v", resVI.Total, err)
	}

	resEN, err := store.Search("RE-REGISTRATION", "vi-en", "", "", "", 50)
	if err != nil || resEN.Total != 0 {
		t.Fatalf("expected 0 results for English term in vi-en mode, got %d", resEN.Total)
	}

	resEN2, err := store.Search("RE-REGISTRATION", "en-vi", "", "", "", 50)
	if err != nil || resEN2.Total == 0 || resEN2.Results[0].MatchedSide != "en" {
		t.Fatalf("expected EN->VI match for RE-REGISTRATION, got %+v", resEN2)
	}

	// Ranking: Quê quán definitive (Homeland) should rank ahead of corpus
	resQ, err := store.Search("Quê quán", "auto", "", "", "", 50)
	if err != nil || resQ.Total < 2 {
		t.Fatalf("expected >=2 variants for Quê quán, got %d", resQ.Total)
	}
	if resQ.Results[0].Status != "definitive" {
		t.Fatalf("expected definitive variant first, got %q", resQ.Results[0].Status)
	}
}

func TestAtomicCRUDPathTraversalAndRoundTrip(t *testing.T) {
	tmpDir := t.TempDir()
	dbDir, err := resolveAndSeedDB(filepath.Join(tmpDir, "db"))
	if err != nil {
		t.Fatalf("seed failed: %v", err)
	}
	store, err := NewDictStore(dbDir)
	if err != nil {
		t.Fatalf("NewDictStore failed: %v", err)
	}

	// Path traversal checks
	for _, bad := range []string{"../evil", "../../etc/passwd", "packs/evil", "BadUpper", "", "a/b"} {
		if _, err := store.ValidatePackID(bad); err == nil {
			t.Fatalf("expected ValidatePackID(%q) to fail", bad)
		}
	}

	// Create with NFD input -> stored as NFC (including doc_year & form_code)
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
	if created.VI != "Giấy xác nhận" {
		t.Fatalf("expected NFC VI, got %q", created.VI)
	}
	if created.DocYear != "2024" || created.FormCode != "Mẫu 01-TT" {
		t.Fatalf("expected DocYear='2024' & NFC FormCode='Mẫu 01-TT', got %q %q", created.DocYear, created.FormCode)
	}

	// Update & move pack
	updated, err := store.UpdateEntry(created.ID, map[string]json.RawMessage{
		"pack_id":   json.RawMessage(`"us_legal_and_medical"`),
		"en":        json.RawMessage(`"Updated Confirmation"`),
		"doc_year":  json.RawMessage(`"2025"`),
		"form_code": json.RawMessage(`"Mẫu 02-TT"`),
	})
	if err != nil {
		t.Fatalf("UpdateEntry failed: %v", err)
	}
	if updated.PackID != "us_legal_and_medical" || updated.EN != "Updated Confirmation" || updated.DocYear != "2025" || updated.FormCode != "Mẫu 02-TT" {
		t.Fatalf("unexpected updated entry: %+v", updated)
	}

	// Reload from disk to verify atomic persistence
	reloaded, err := NewDictStore(dbDir)
	if err != nil {
		t.Fatalf("reload failed: %v", err)
	}
	found, err := reloaded.Search("Updated Confirmation", "en-vi", "", "", "", 10)
	if err != nil || found.Total != 1 {
		t.Fatalf("expected persisted updated entry after reload, got %+v", found)
	}

	// Delete
	if _, err := reloaded.DeleteEntry(created.ID); err != nil {
		t.Fatalf("DeleteEntry failed: %v", err)
	}

	// CSV BOM export & import round-trip
	csvBytes, err := reloaded.ExportCSV("birth_certificates")
	if err != nil {
		t.Fatalf("ExportCSV failed: %v", err)
	}
	if !bytes.HasPrefix(csvBytes, []byte{0xEF, 0xBB, 0xBF}) {
		t.Fatal("expected UTF-8 BOM prefix in exported CSV")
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

	// JSON bundle export & replace import
	bundle, err := reloaded.ExportJSON("all")
	if err != nil {
		t.Fatalf("ExportJSON failed: %v", err)
	}
	bundleBytes, _ := json.Marshal(bundle)
	rep, err := reloaded.ImportData("json", bundleBytes, "replace", "")
	if err != nil || rep.TotalEntries != summaryLegacy.TotalEntries {
		t.Fatalf("JSON replace round-trip failed: rep=%+v err=%v", rep, err)
	}
}

func TestHTTPEndpoints(t *testing.T) {
	tmpDir := t.TempDir()
	dbDir, err := resolveAndSeedDB(filepath.Join(tmpDir, "db"))
	if err != nil {
		t.Fatalf("seed failed: %v", err)
	}
	store, err := NewDictStore(dbDir)
	if err != nil {
		t.Fatalf("NewDictStore failed: %v", err)
	}
	ts := httptest.NewServer(newRouter(store))
	defer ts.Close()

	// UI & Logo & Health & Meta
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

	resp, err = http.Get(ts.URL + "/api/meta")
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("GET /api/meta failed: %v", err)
	}
	var meta MetaResponse
	_ = json.NewDecoder(resp.Body).Decode(&meta)
	_ = resp.Body.Close()
	if len(meta.Packs) != 7 || meta.TotalEntries < 427 {
		t.Fatalf("unexpected meta: %+v", meta)
	}

	// Search queries
	for _, q := range []string{"Họ và tên", "Quê quán", "Chứng nhận sao y bản chính", "Trạm y tế xã"} {
		resp, err := http.Get(ts.URL + "/api/search?dir=vi-en&q=" + url.QueryEscape(q))
		if err != nil || resp.StatusCode != http.StatusOK {
			t.Fatalf("search %q failed: %v", q, err)
		}
		var sr SearchResponse
		_ = json.NewDecoder(resp.Body).Decode(&sr)
		_ = resp.Body.Close()
		if sr.Total == 0 {
			t.Fatalf("expected results for VI->EN %q", q)
		}
	}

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

	// Path traversal via HTTP
	resp, err = http.Get(ts.URL + "/api/export?format=json&pack=../../etc")
	if err != nil || resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("expected 400 on path traversal, got resp=%v err=%v", resp, err)
	}
	_ = resp.Body.Close()
}
