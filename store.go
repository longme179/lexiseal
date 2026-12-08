package main

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"sync"
)

var (
	packIDRe  = regexp.MustCompile(`^[a-z0-9][a-z0-9_-]{0,63}$`)
	entryIDRe = regexp.MustCompile(`^[^\s/\\]{1,128}$`)

	validDirections = map[string]bool{
		"vi->en":        true,
		"en->vi":        true,
		"bidirectional": true,
	}
	directionAliases = map[string]string{
		"vi-en": "vi->en",
		"en-vi": "en->vi",
	}
	validStatuses = []string{"definitive", "verified_sample", "session_verified", "corpus"}
	statusRank    = map[string]int{
		"definitive":       4,
		"verified_sample":  3,
		"session_verified": 2,
		"corpus":           1,
	}
	csvColumns = []string{
		"id", "pack_id", "vi", "en", "doc_types",
		"form_variant", "doc_year", "form_code", "direction_origin", "status", "notes", "source",
	}
)

type ValidationError struct{ Msg string }

func (e *ValidationError) Error() string { return e.Msg }

type NotFoundError struct{ Msg string }

func (e *NotFoundError) Error() string { return e.Msg }

type ConflictError struct{ Msg string }

func (e *ConflictError) Error() string { return e.Msg }

type Entry struct {
	ID              string   `json:"id"`
	VI              string   `json:"vi"`
	EN              string   `json:"en"`
	DocTypes        []string `json:"doc_types"`
	FormVariant     string   `json:"form_variant"`
	DocYear         string   `json:"doc_year"`
	FormCode        string   `json:"form_code"`
	DirectionOrigin string   `json:"direction_origin"`
	Status          string   `json:"status"`
	Notes           string   `json:"notes"`
	Source          string   `json:"source"`
}

type PackFile struct {
	PackID  string  `json:"pack_id"`
	Name    string  `json:"name"`
	Entries []Entry `json:"entries"`
}

type ManifestPack struct {
	ID          string   `json:"id"`
	Name        string   `json:"name"`
	Description string   `json:"description"`
	File        string   `json:"file"`
	DocTypes    []string `json:"doc_types"`
}

type Manifest struct {
	SchemaVersion string         `json:"schema_version"`
	Packs         []ManifestPack `json:"packs"`
}

type SearchResult struct {
	Entry
	PackID      string `json:"pack_id"`
	PackName    string `json:"pack_name"`
	MatchedSide string `json:"matched_side"`
	MatchType   string `json:"match_type"`
}

type SearchResponse struct {
	Query     string         `json:"query"`
	Direction string         `json:"direction"`
	Total     int            `json:"total"`
	Results   []SearchResult `json:"results"`
}

type MetaPack struct {
	ID          string   `json:"id"`
	Name        string   `json:"name"`
	Description string   `json:"description"`
	Count       int      `json:"count"`
	DocTypes    []string `json:"doc_types"`
}

type MetaResponse struct {
	SchemaVersion string     `json:"schema_version"`
	TotalEntries  int        `json:"total_entries"`
	Packs         []MetaPack `json:"packs"`
	DocTypes      []string   `json:"doc_types"`
	Statuses      []string   `json:"statuses"`
	Directions    []string   `json:"directions"`
}

type ImportSummary struct {
	Added        int      `json:"added"`
	Updated      int      `json:"updated"`
	Packs        []string `json:"packs"`
	TotalEntries int      `json:"total_entries"`
}

type entryRef struct {
	packID string
	entry  Entry
}

type DictStore struct {
	dbDir        string
	manifestPath string
	packsDir     string
	mu           sync.RWMutex
	manifest     Manifest
	packOrder    []string
	packs        map[string]*PackFile
	entriesByID  map[string]entryRef
}

func NewDictStore(dbDir string) (*DictStore, error) {
	absDB, err := filepath.Abs(dbDir)
	if err != nil {
		return nil, err
	}
	s := &DictStore{
		dbDir:        absDB,
		manifestPath: filepath.Join(absDB, "manifest.json"),
		packsDir:     filepath.Join(absDB, "packs"),
		packs:        make(map[string]*PackFile),
		entriesByID:  make(map[string]entryRef),
	}
	if err := s.Reload(); err != nil {
		return nil, err
	}
	return s, nil
}

func isSubPath(baseDir, target string) bool {
	rel, err := filepath.Rel(baseDir, target)
	if err != nil {
		return false
	}
	if rel == "." || rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) || filepath.IsAbs(rel) {
		return false
	}
	return true
}

func (s *DictStore) ValidatePackID(packID string) (string, error) {
	pid := NormalizeNFC(packID)
	if !packIDRe.MatchString(pid) {
		return "", &ValidationError{Msg: fmt.Sprintf("Invalid pack_id '%s'. Must match ^[a-z0-9][a-z0-9_-]{0,63}$.", packID)}
	}
	candidate := filepath.Clean(filepath.Join(s.packsDir, pid+".json"))
	if !isSubPath(s.packsDir, candidate) {
		return "", &ValidationError{Msg: fmt.Sprintf("Unsafe pack path for '%s'.", packID)}
	}
	return candidate, nil
}

func (s *DictStore) resolveManifestPackFile(packID, relFile string) (string, error) {
	if _, err := s.ValidatePackID(packID); err != nil {
		return "", err
	}
	rel := strings.ReplaceAll(NormalizeNFC(relFile), "\\", "/")
	if rel == "" || strings.HasPrefix(rel, "/") || strings.Contains(rel, "..") {
		return "", &ValidationError{Msg: fmt.Sprintf("Unsafe pack file path '%s'.", relFile)}
	}
	candidate := filepath.Clean(filepath.Join(s.dbDir, filepath.FromSlash(rel)))
	if !isSubPath(s.packsDir, candidate) {
		return "", &ValidationError{Msg: fmt.Sprintf("Pack file '%s' escapes packs directory.", relFile)}
	}
	return candidate, nil
}

func atomicWriteJSON(targetPath string, payload any) error {
	dir := filepath.Dir(targetPath)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	data, err := json.MarshalIndent(payload, "", "  ")
	if err != nil {
		return err
	}
	data = append(data, '\n')

	tmpFile, err := os.CreateTemp(dir, ".tmp_*.json")
	if err != nil {
		return err
	}
	tmpName := tmpFile.Name()
	cleanup := func() {
		_ = tmpFile.Close()
		_ = os.Remove(tmpName)
	}
	if _, err := tmpFile.Write(data); err != nil {
		cleanup()
		return err
	}
	if err := tmpFile.Sync(); err != nil {
		cleanup()
		return err
	}
	if err := tmpFile.Close(); err != nil {
		_ = os.Remove(tmpName)
		return err
	}
	if err := os.Rename(tmpName, targetPath); err != nil {
		_ = os.Remove(tmpName)
		return err
	}
	return nil
}

func normalizeDocTypes(raw []string) []string {
	seen := make(map[string]bool)
	out := make([]string, 0, len(raw))
	for _, item := range raw {
		v := NormalizeNFC(item)
		if v != "" && !seen[v] {
			seen[v] = true
			out = append(out, v)
		}
	}
	return out
}

func parseDocTypesString(s string) []string {
	sep := ","
	if strings.Contains(s, "|") {
		sep = "|"
	}
	return normalizeDocTypes(strings.Split(s, sep))
}

func normalizeEntry(raw Entry, packID string, existingIDs map[string]struct{}) (Entry, error) {
	vi := NormalizeNFC(raw.VI)
	en := NormalizeNFC(raw.EN)
	if vi == "" {
		return Entry{}, &ValidationError{Msg: "Field 'vi' must be non-empty."}
	}
	if en == "" {
		return Entry{}, &ValidationError{Msg: "Field 'en' must be non-empty."}
	}

	eid := NormalizeNFC(raw.ID)
	if eid == "" {
		if existingIDs == nil {
			return Entry{}, &ValidationError{Msg: "Field 'id' must be non-empty."}
		}
		eid = SlugifyID(packID, vi, existingIDs)
	} else if !entryIDRe.MatchString(eid) {
		return Entry{}, &ValidationError{Msg: fmt.Sprintf("Invalid entry id '%s'.", eid)}
	}

	dir := NormalizeNFC(raw.DirectionOrigin)
	if dir == "" {
		dir = "vi->en"
	}
	if alias, ok := directionAliases[dir]; ok {
		dir = alias
	}
	if !validDirections[dir] {
		return Entry{}, &ValidationError{Msg: fmt.Sprintf("Invalid direction_origin '%s'.", dir)}
	}

	status := NormalizeNFC(raw.Status)
	if status == "" {
		status = "corpus"
	}
	if _, ok := statusRank[status]; !ok {
		return Entry{}, &ValidationError{Msg: fmt.Sprintf("Invalid status '%s'.", status)}
	}

	return Entry{
		ID:              eid,
		VI:              vi,
		EN:              en,
		DocTypes:        normalizeDocTypes(raw.DocTypes),
		FormVariant:     NormalizeNFC(raw.FormVariant),
		DocYear:         NormalizeNFC(raw.DocYear),
		FormCode:        NormalizeNFC(raw.FormCode),
		DirectionOrigin: dir,
		Status:          status,
		Notes:           NormalizeNFC(raw.Notes),
		Source:          NormalizeNFC(raw.Source),
	}, nil
}

func (s *DictStore) Reload() error {
	s.mu.Lock()
	defer s.mu.Unlock()

	if err := os.MkdirAll(s.packsDir, 0o755); err != nil {
		return err
	}
	rawManifest, err := os.ReadFile(s.manifestPath)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			s.manifest = Manifest{SchemaVersion: "1.0", Packs: []ManifestPack{}}
			s.packOrder = nil
			s.packs = make(map[string]*PackFile)
			s.entriesByID = make(map[string]entryRef)
			return nil
		}
		return err
	}

	var manifest Manifest
	if err := json.Unmarshal(rawManifest, &manifest); err != nil {
		return err
	}
	if NormalizeNFC(manifest.SchemaVersion) == "" {
		manifest.SchemaVersion = "1.0"
	}

	loadedPacks := make(map[string]*PackFile)
	packOrder := make([]string, 0, len(manifest.Packs))
	entriesByID := make(map[string]entryRef)

	for _, pm := range manifest.Packs {
		pid := NormalizeNFC(pm.ID)
		relFile := pm.File
		if relFile == "" {
			relFile = "packs/" + pid + ".json"
		}
		packPath, err := s.resolveManifestPackFile(pid, relFile)
		if err != nil {
			return err
		}
		packOrder = append(packOrder, pid)

		rawPack, err := os.ReadFile(packPath)
		if err != nil {
			if errors.Is(err, os.ErrNotExist) {
				name := NormalizeNFC(pm.Name)
				if name == "" {
					name = pid
				}
				loadedPacks[pid] = &PackFile{PackID: pid, Name: name, Entries: []Entry{}}
				continue
			}
			return err
		}

		var pf PackFile
		if err := json.Unmarshal(rawPack, &pf); err != nil {
			return err
		}
		name := NormalizeNFC(pf.Name)
		if name == "" {
			name = NormalizeNFC(pm.Name)
		}
		if name == "" {
			name = pid
		}
		normEntries := make([]Entry, 0, len(pf.Entries))
		for _, re := range pf.Entries {
			ne, err := normalizeEntry(re, pid, nil)
			if err != nil {
				return err
			}
			if _, dup := entriesByID[ne.ID]; dup {
				return &ValidationError{Msg: fmt.Sprintf("Duplicate entry id '%s' across packs.", ne.ID)}
			}
			entriesByID[ne.ID] = entryRef{packID: pid, entry: ne}
			normEntries = append(normEntries, ne)
		}
		loadedPacks[pid] = &PackFile{PackID: pid, Name: name, Entries: normEntries}
	}

	s.manifest = manifest
	s.packOrder = packOrder
	s.packs = loadedPacks
	s.entriesByID = entriesByID
	return nil
}

func (s *DictStore) savePackLocked(packID string) error {
	packPath, err := s.ValidatePackID(packID)
	if err != nil {
		return err
	}
	p := s.packs[packID]
	return atomicWriteJSON(packPath, PackFile{
		PackID:  packID,
		Name:    p.Name,
		Entries: p.Entries,
	})
}

func (s *DictStore) syncManifestAndSaveLocked() error {
	metaByID := make(map[string]ManifestPack, len(s.manifest.Packs))
	for _, pm := range s.manifest.Packs {
		metaByID[NormalizeNFC(pm.ID)] = pm
	}
	newPacks := make([]ManifestPack, 0, len(s.packOrder))
	for _, pid := range s.packOrder {
		pack := s.packs[pid]
		dtSet := make(map[string]bool)
		for _, e := range pack.Entries {
			for _, dt := range e.DocTypes {
				dtSet[dt] = true
			}
		}
		dts := make([]string, 0, len(dtSet))
		for dt := range dtSet {
			dts = append(dts, dt)
		}
		sort.Strings(dts)
		existing := metaByID[pid]
		if len(dts) == 0 {
			dts = existing.DocTypes
		}
		if dts == nil {
			dts = []string{}
		}
		newPacks = append(newPacks, ManifestPack{
			ID:          pid,
			Name:        pack.Name,
			Description: NormalizeNFC(existing.Description),
			File:        "packs/" + pid + ".json",
			DocTypes:    dts,
		})
	}
	s.manifest.Packs = newPacks
	return atomicWriteJSON(s.manifestPath, s.manifest)
}

func (s *DictStore) GetMeta() MetaResponse {
	s.mu.RLock()
	defer s.mu.RUnlock()

	descByID := make(map[string]string, len(s.manifest.Packs))
	for _, pm := range s.manifest.Packs {
		descByID[NormalizeNFC(pm.ID)] = NormalizeNFC(pm.Description)
	}
	allDTs := make(map[string]bool)
	packsOut := make([]MetaPack, 0, len(s.packOrder))

	for _, pid := range s.packOrder {
		pack := s.packs[pid]
		pDTSet := make(map[string]bool)
		for _, e := range pack.Entries {
			for _, dt := range e.DocTypes {
				pDTSet[dt] = true
				allDTs[dt] = true
			}
		}
		pDTs := make([]string, 0, len(pDTSet))
		for dt := range pDTSet {
			pDTs = append(pDTs, dt)
		}
		sort.Strings(pDTs)
		packsOut = append(packsOut, MetaPack{
			ID:          pid,
			Name:        pack.Name,
			Description: descByID[pid],
			Count:       len(pack.Entries),
			DocTypes:    pDTs,
		})
	}

	dtList := make([]string, 0, len(allDTs))
	for dt := range allDTs {
		dtList = append(dtList, dt)
	}
	sort.Strings(dtList)

	sv := s.manifest.SchemaVersion
	if sv == "" {
		sv = "1.0"
	}
	return MetaResponse{
		SchemaVersion: sv,
		TotalEntries:  len(s.entriesByID),
		Packs:         packsOut,
		DocTypes:      dtList,
		Statuses:      append([]string(nil), validStatuses...),
		Directions:    []string{"auto", "vi-en", "en-vi"},
	}
}

func scoreField(qFold, qNFCLower string, qTokens []string, target string) (int, float64, bool) {
	tFold := FoldText(target)
	if tFold == "" {
		return 0, 0, false
	}
	tNFCLower := strings.ToLower(NormalizeNFC(target))
	if tFold == qFold {
		exact := 0.0
		if tNFCLower == qNFCLower {
			exact = 1.0
		}
		return 4, exact, true
	}
	if strings.HasPrefix(tFold, qFold) {
		return 3, -float64(len(tFold)), true
	}
	if len(qTokens) > 0 {
		tTokens := Tokenize(tFold)
		tSet := make(map[string]bool, len(tTokens))
		for _, t := range tTokens {
			tSet[t] = true
		}
		allPresent := true
		for _, qt := range qTokens {
			if !tSet[qt] {
				allPresent = false
				break
			}
		}
		if allPresent {
			return 2, -float64(len(tFold)), true
		}
	}
	if strings.Contains(tFold, qFold) {
		return 1, -float64(len(tFold)), true
	}
	return 0, 0, false
}

type scoredItem struct {
	tier       int
	subscore   float64
	statusRank int
	viFold     string
	id         string
	res        SearchResult
}

func (s *DictStore) Search(q, direction, docType, packID, status string, limit int) (SearchResponse, error) {
	if direction == "" {
		direction = "auto"
	}
	if direction != "auto" && direction != "vi-en" && direction != "en-vi" {
		return SearchResponse{}, &ValidationError{Msg: fmt.Sprintf("Invalid direction '%s'. Use auto, vi-en, or en-vi.", direction)}
	}
	if limit < 1 {
		limit = 200
	}
	if limit > 1000 {
		limit = 1000
	}

	qClean := NormalizeNFC(q)
	qFold := FoldText(qClean)
	qNFCLower := strings.ToLower(qClean)
	qTokens := Tokenize(qFold)
	dtFilter := NormalizeNFC(docType)
	packFilter := NormalizeNFC(packID)
	statusFilter := NormalizeNFC(status)
	diacriticsInQ := HasVietnameseDiacritics(qClean)

	s.mu.RLock()
	defer s.mu.RUnlock()

	var scored []scoredItem
	for _, pid := range s.packOrder {
		if packFilter != "" && pid != packFilter {
			continue
		}
		pack := s.packs[pid]
		for _, entry := range pack.Entries {
			if dtFilter != "" {
				foundDT := false
				for _, dt := range entry.DocTypes {
					if dt == dtFilter {
						foundDT = true
						break
					}
				}
				if !foundDT {
					continue
				}
			}
			if statusFilter != "" && entry.Status != statusFilter {
				continue
			}

			if qFold == "" {
				side := "vi"
				if direction == "en-vi" {
					side = "en"
				}
				scored = append(scored, scoredItem{
					tier:       0,
					statusRank: statusRank[entry.Status],
					viFold:     FoldText(entry.VI),
					id:         entry.ID,
					res: SearchResult{
						Entry:       entry,
						PackID:      pid,
						PackName:    pack.Name,
						MatchedSide: side,
						MatchType:   "all",
					},
				})
				continue
			}

			var viTier, enTier int
			var viSub, enSub float64
			var viOK, enOK bool

			if direction == "auto" || direction == "vi-en" {
				viTier, viSub, viOK = scoreField(qFold, qNFCLower, qTokens, entry.VI)
			}
			if direction == "auto" || direction == "en-vi" {
				enTier, enSub, enOK = scoreField(qFold, qNFCLower, qTokens, entry.EN)
			}
			if !viOK && !enOK {
				continue
			}

			var bestTier int
			var bestSub float64
			var matchedSide string
			if viOK && enOK {
				viBetterOrEqual := viTier > enTier || (viTier == enTier && viSub >= enSub)
				if diacriticsInQ || viBetterOrEqual {
					bestTier, bestSub, matchedSide = viTier, viSub, "vi"
				} else {
					bestTier, bestSub, matchedSide = enTier, enSub, "en"
				}
			} else if viOK {
				bestTier, bestSub, matchedSide = viTier, viSub, "vi"
			} else {
				bestTier, bestSub, matchedSide = enTier, enSub, "en"
			}

			matchLabel := map[int]string{4: "exact", 3: "prefix", 2: "token", 1: "substring"}[bestTier]
			scored = append(scored, scoredItem{
				tier:       bestTier,
				subscore:   bestSub,
				statusRank: statusRank[entry.Status],
				viFold:     FoldText(entry.VI),
				id:         entry.ID,
				res: SearchResult{
					Entry:       entry,
					PackID:      pid,
					PackName:    pack.Name,
					MatchedSide: matchedSide,
					MatchType:   matchLabel,
				},
			})
		}
	}

	sort.Slice(scored, func(i, j int) bool {
		a, b := scored[i], scored[j]
		if a.tier != b.tier {
			return a.tier > b.tier
		}
		if a.subscore != b.subscore {
			return a.subscore > b.subscore
		}
		if a.statusRank != b.statusRank {
			return a.statusRank > b.statusRank
		}
		if a.viFold != b.viFold {
			return a.viFold < b.viFold
		}
		return a.id < b.id
	})

	total := len(scored)
	outLen := total
	if outLen > limit {
		outLen = limit
	}
	results := make([]SearchResult, outLen)
	for i := 0; i < outLen; i++ {
		results[i] = scored[i].res
	}

	return SearchResponse{
		Query:     qClean,
		Direction: direction,
		Total:     total,
		Results:   results,
	}, nil
}

type EntryPayload struct {
	PackID          string   `json:"pack_id"`
	ID              string   `json:"id"`
	VI              string   `json:"vi"`
	EN              string   `json:"en"`
	DocTypes        []string `json:"doc_types"`
	FormVariant     string   `json:"form_variant"`
	DocYear         string   `json:"doc_year"`
	FormCode        string   `json:"form_code"`
	DirectionOrigin string   `json:"direction_origin"`
	Status          string   `json:"status"`
	Notes           string   `json:"notes"`
	Source          string   `json:"source"`
}

func (s *DictStore) CreateEntry(payload EntryPayload) (SearchResult, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	pid := NormalizeNFC(payload.PackID)
	if _, err := s.ValidatePackID(pid); err != nil {
		return SearchResult{}, err
	}
	pack, exists := s.packs[pid]
	if !exists {
		return SearchResult{}, &NotFoundError{Msg: fmt.Sprintf("Pack '%s' not found.", pid)}
	}

	existingIDs := make(map[string]struct{}, len(s.entriesByID))
	for k := range s.entriesByID {
		existingIDs[k] = struct{}{}
	}
	entry, err := normalizeEntry(Entry{
		ID:              payload.ID,
		VI:              payload.VI,
		EN:              payload.EN,
		DocTypes:        payload.DocTypes,
		FormVariant:     payload.FormVariant,
		DocYear:         payload.DocYear,
		FormCode:        payload.FormCode,
		DirectionOrigin: payload.DirectionOrigin,
		Status:          payload.Status,
		Notes:           payload.Notes,
		Source:          payload.Source,
	}, pid, existingIDs)
	if err != nil {
		return SearchResult{}, err
	}
	if _, dup := s.entriesByID[entry.ID]; dup {
		return SearchResult{}, &ConflictError{Msg: fmt.Sprintf("Entry id '%s' already exists.", entry.ID)}
	}

	pack.Entries = append(pack.Entries, entry)
	s.entriesByID[entry.ID] = entryRef{packID: pid, entry: entry}
	if err := s.savePackLocked(pid); err != nil {
		return SearchResult{}, err
	}
	if err := s.syncManifestAndSaveLocked(); err != nil {
		return SearchResult{}, err
	}
	return SearchResult{Entry: entry, PackID: pid, PackName: pack.Name}, nil
}

func (s *DictStore) UpdateEntry(entryID string, rawMap map[string]json.RawMessage) (SearchResult, error) {
	eid := NormalizeNFC(entryID)
	s.mu.Lock()
	defer s.mu.Unlock()

	ref, exists := s.entriesByID[eid]
	if !exists {
		return SearchResult{}, &NotFoundError{Msg: fmt.Sprintf("Entry '%s' not found.", eid)}
	}
	oldPID := ref.packID
	merged := ref.entry
	newPID := oldPID

	if raw, ok := rawMap["pack_id"]; ok {
		var v string
		if err := json.Unmarshal(raw, &v); err == nil && NormalizeNFC(v) != "" {
			newPID = NormalizeNFC(v)
		}
	}
	if _, err := s.ValidatePackID(newPID); err != nil {
		return SearchResult{}, err
	}
	if _, ok := s.packs[newPID]; !ok {
		return SearchResult{}, &NotFoundError{Msg: fmt.Sprintf("Pack '%s' not found.", newPID)}
	}

	if raw, ok := rawMap["vi"]; ok {
		_ = json.Unmarshal(raw, &merged.VI)
	}
	if raw, ok := rawMap["en"]; ok {
		_ = json.Unmarshal(raw, &merged.EN)
	}
	if raw, ok := rawMap["doc_types"]; ok {
		var dts []string
		if err := json.Unmarshal(raw, &dts); err == nil {
			merged.DocTypes = dts
		} else {
			var dtStr string
			if err := json.Unmarshal(raw, &dtStr); err == nil {
				merged.DocTypes = parseDocTypesString(dtStr)
			}
		}
	}
	if raw, ok := rawMap["form_variant"]; ok {
		_ = json.Unmarshal(raw, &merged.FormVariant)
	}
	if raw, ok := rawMap["doc_year"]; ok {
		_ = json.Unmarshal(raw, &merged.DocYear)
	}
	if raw, ok := rawMap["form_code"]; ok {
		_ = json.Unmarshal(raw, &merged.FormCode)
	}
	if raw, ok := rawMap["direction_origin"]; ok {
		_ = json.Unmarshal(raw, &merged.DirectionOrigin)
	}
	if raw, ok := rawMap["status"]; ok {
		_ = json.Unmarshal(raw, &merged.Status)
	}
	if raw, ok := rawMap["notes"]; ok {
		_ = json.Unmarshal(raw, &merged.Notes)
	}
	if raw, ok := rawMap["source"]; ok {
		_ = json.Unmarshal(raw, &merged.Source)
	}
	merged.ID = eid

	updated, err := normalizeEntry(merged, newPID, nil)
	if err != nil {
		return SearchResult{}, err
	}

	if newPID == oldPID {
		entries := s.packs[oldPID].Entries
		for i := range entries {
			if entries[i].ID == eid {
				entries[i] = updated
				break
			}
		}
		s.entriesByID[eid] = entryRef{packID: oldPID, entry: updated}
		if err := s.savePackLocked(oldPID); err != nil {
			return SearchResult{}, err
		}
	} else {
		oldEntries := s.packs[oldPID].Entries
		filtered := make([]Entry, 0, len(oldEntries))
		for _, e := range oldEntries {
			if e.ID != eid {
				filtered = append(filtered, e)
			}
		}
		s.packs[oldPID].Entries = filtered
		s.packs[newPID].Entries = append(s.packs[newPID].Entries, updated)
		s.entriesByID[eid] = entryRef{packID: newPID, entry: updated}
		if err := s.savePackLocked(oldPID); err != nil {
			return SearchResult{}, err
		}
		if err := s.savePackLocked(newPID); err != nil {
			return SearchResult{}, err
		}
	}

	if err := s.syncManifestAndSaveLocked(); err != nil {
		return SearchResult{}, err
	}
	return SearchResult{Entry: updated, PackID: newPID, PackName: s.packs[newPID].Name}, nil
}

func (s *DictStore) DeleteEntry(entryID string) (map[string]string, error) {
	eid := NormalizeNFC(entryID)
	s.mu.Lock()
	defer s.mu.Unlock()

	ref, exists := s.entriesByID[eid]
	if !exists {
		return nil, &NotFoundError{Msg: fmt.Sprintf("Entry '%s' not found.", eid)}
	}
	delete(s.entriesByID, eid)
	pid := ref.packID
	filtered := make([]Entry, 0, len(s.packs[pid].Entries))
	for _, e := range s.packs[pid].Entries {
		if e.ID != eid {
			filtered = append(filtered, e)
		}
	}
	s.packs[pid].Entries = filtered
	if err := s.savePackLocked(pid); err != nil {
		return nil, err
	}
	if err := s.syncManifestAndSaveLocked(); err != nil {
		return nil, err
	}
	return map[string]string{"deleted": eid, "pack_id": pid, "vi": ref.entry.VI}, nil
}

type BundleExport struct {
	SchemaVersion string     `json:"schema_version"`
	Packs         []PackFile `json:"packs"`
}

func (s *DictStore) ExportJSON(packID string) (any, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()

	if packID == "" || packID == "all" {
		packs := make([]PackFile, 0, len(s.packOrder))
		for _, pid := range s.packOrder {
			p := s.packs[pid]
			entriesCopy := append([]Entry(nil), p.Entries...)
			packs = append(packs, PackFile{PackID: pid, Name: p.Name, Entries: entriesCopy})
		}
		sv := s.manifest.SchemaVersion
		if sv == "" {
			sv = "1.0"
		}
		return BundleExport{SchemaVersion: sv, Packs: packs}, nil
	}

	if _, err := s.ValidatePackID(packID); err != nil {
		return nil, err
	}
	p, ok := s.packs[packID]
	if !ok {
		return nil, &NotFoundError{Msg: fmt.Sprintf("Pack '%s' not found.", packID)}
	}
	return PackFile{
		PackID:  packID,
		Name:    p.Name,
		Entries: append([]Entry(nil), p.Entries...),
	}, nil
}

func (s *DictStore) ExportCSV(packID string) ([]byte, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()

	var targetIDs []string
	if packID != "" && packID != "all" {
		if _, err := s.ValidatePackID(packID); err != nil {
			return nil, err
		}
		if _, ok := s.packs[packID]; !ok {
			return nil, &NotFoundError{Msg: fmt.Sprintf("Pack '%s' not found.", packID)}
		}
		targetIDs = []string{packID}
	} else {
		targetIDs = s.packOrder
	}

	var buf bytes.Buffer
	buf.Write([]byte{0xEF, 0xBB, 0xBF}) // UTF-8 BOM for Excel
	w := csv.NewWriter(&buf)
	w.UseCRLF = true
	if err := w.Write(csvColumns); err != nil {
		return nil, err
	}
	for _, pid := range targetIDs {
		p := s.packs[pid]
		for _, e := range p.Entries {
			dir := e.DirectionOrigin
			if dir == "" {
				dir = "vi->en"
			}
			st := e.Status
			if st == "" {
				st = "corpus"
			}
			row := []string{
				e.ID,
				pid,
				e.VI,
				e.EN,
				strings.Join(e.DocTypes, "|"),
				e.FormVariant,
				e.DocYear,
				e.FormCode,
				dir,
				st,
				e.Notes,
				e.Source,
			}
			if err := w.Write(row); err != nil {
				return nil, err
			}
		}
	}
	w.Flush()
	if err := w.Error(); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

func (s *DictStore) ImportData(fmtName string, rawBytes []byte, mode, targetPackID string) (ImportSummary, error) {
	if mode != "merge" && mode != "replace" {
		return ImportSummary{}, &ValidationError{Msg: "Import mode must be 'merge' or 'replace'."}
	}
	if fmtName != "json" && fmtName != "csv" {
		return ImportSummary{}, &ValidationError{Msg: "Import format must be 'json' or 'csv'."}
	}

	trimmed := bytes.TrimPrefix(rawBytes, []byte{0xEF, 0xBB, 0xBF})

	type incomingPack struct {
		name    string
		entries []Entry
	}
	incoming := make(map[string]*incomingPack)
	var incomingOrder []string
	addIncoming := func(pid, name string, e Entry) {
		ip, ok := incoming[pid]
		if !ok {
			ip = &incomingPack{name: name}
			incoming[pid] = ip
			incomingOrder = append(incomingOrder, pid)
		}
		if name != "" && ip.name == pid {
			ip.name = name
		}
		ip.entries = append(ip.entries, e)
	}

	if fmtName == "json" {
		var probe struct {
			PackID  string `json:"pack_id"`
			ID      string `json:"id"`
			Name    string `json:"name"`
			Entries []Entry `json:"entries"`
			Packs   []struct {
				PackID  string  `json:"pack_id"`
				ID      string  `json:"id"`
				Name    string  `json:"name"`
				Entries []Entry `json:"entries"`
			} `json:"packs"`
		}
		if err := json.Unmarshal(trimmed, &probe); err != nil {
			return ImportSummary{}, &ValidationError{Msg: fmt.Sprintf("Invalid JSON: %v", err)}
		}
		if len(probe.Packs) > 0 {
			for _, p := range probe.Packs {
				pid := NormalizeNFC(p.PackID)
				if pid == "" {
					pid = NormalizeNFC(p.ID)
				}
				if _, err := s.ValidatePackID(pid); err != nil {
					return ImportSummary{}, err
				}
				name := NormalizeNFC(p.Name)
				if name == "" {
					name = pid
				}
				incoming[pid] = &incomingPack{name: name, entries: p.Entries}
				incomingOrder = append(incomingOrder, pid)
			}
		} else if probe.Entries != nil {
			pid := NormalizeNFC(targetPackID)
			if pid == "" {
				pid = NormalizeNFC(probe.PackID)
			}
			if pid == "" {
				pid = NormalizeNFC(probe.ID)
			}
			if _, err := s.ValidatePackID(pid); err != nil {
				return ImportSummary{}, err
			}
			name := NormalizeNFC(probe.Name)
			if name == "" {
				name = pid
			}
			incoming[pid] = &incomingPack{name: name, entries: probe.Entries}
			incomingOrder = append(incomingOrder, pid)
		} else {
			return ImportSummary{}, &ValidationError{Msg: "JSON must be a pack ({pack_id, entries}) or bundle ({packs: [...]})."}
		}
	} else {
		r := csv.NewReader(bytes.NewReader(trimmed))
		header, err := r.Read()
		if err != nil {
			return ImportSummary{}, &ValidationError{Msg: "Empty or invalid CSV."}
		}
		colIdx := make(map[string]int, len(header))
		for i, col := range header {
			colIdx[strings.TrimSpace(col)] = i
		}
		if _, hasVI := colIdx["vi"]; !hasVI {
			return ImportSummary{}, &ValidationError{Msg: "CSV must include 'vi' and 'en' columns."}
		}
		if _, hasEN := colIdx["en"]; !hasEN {
			return ImportSummary{}, &ValidationError{Msg: "CSV must include 'vi' and 'en' columns."}
		}
		getCol := func(row []string, name string) string {
			idx, ok := colIdx[name]
			if !ok || idx >= len(row) {
				return ""
			}
			return row[idx]
		}
		for {
			row, err := r.Read()
			if errors.Is(err, io.EOF) {
				break
			}
			if err != nil {
				return ImportSummary{}, &ValidationError{Msg: fmt.Sprintf("CSV parse error: %v", err)}
			}
			pid := NormalizeNFC(getCol(row, "pack_id"))
			if pid == "" {
				pid = NormalizeNFC(targetPackID)
			}
			if _, err := s.ValidatePackID(pid); err != nil {
				return ImportSummary{}, err
			}
			addIncoming(pid, pid, Entry{
				ID:              getCol(row, "id"),
				VI:              getCol(row, "vi"),
				EN:              getCol(row, "en"),
				DocTypes:        parseDocTypesString(getCol(row, "doc_types")),
				FormVariant:     getCol(row, "form_variant"),
				DocYear:         getCol(row, "doc_year"),
				FormCode:        getCol(row, "form_code"),
				DirectionOrigin: getCol(row, "direction_origin"),
				Status:          getCol(row, "status"),
				Notes:           getCol(row, "notes"),
				Source:          getCol(row, "source"),
			})
		}
	}

	if len(incoming) == 0 {
		return ImportSummary{}, &ValidationError{Msg: "No packs or entries found to import."}
	}

	s.mu.Lock()
	defer s.mu.Unlock()

	added := 0
	updated := 0
	touched := make([]string, 0, len(incomingOrder))

	for _, pid := range incomingOrder {
		pdata := incoming[pid]
		if _, err := s.ValidatePackID(pid); err != nil {
			return ImportSummary{}, err
		}
		pack, exists := s.packs[pid]
		if !exists {
			name := pdata.name
			if name == "" {
				name = pid
			}
			pack = &PackFile{PackID: pid, Name: name, Entries: []Entry{}}
			s.packs[pid] = pack
			s.packOrder = append(s.packOrder, pid)
		} else if pdata.name != "" && pdata.name != pid {
			pack.Name = pdata.name
		}

		if mode == "replace" {
			for _, oldE := range pack.Entries {
				delete(s.entriesByID, oldE.ID)
			}
			pack.Entries = []Entry{}
		}

		existingIDs := make(map[string]struct{}, len(s.entriesByID))
		for k := range s.entriesByID {
			existingIDs[k] = struct{}{}
		}
		packIdx := make(map[string]int, len(pack.Entries))
		for i, e := range pack.Entries {
			packIdx[e.ID] = i
		}

		for _, rawE := range pdata.entries {
			ne, err := normalizeEntry(rawE, pid, existingIDs)
			if err != nil {
				return ImportSummary{}, err
			}
			existingIDs[ne.ID] = struct{}{}

			if ref, dup := s.entriesByID[ne.ID]; dup {
				if ref.packID != pid {
					return ImportSummary{}, &ConflictError{Msg: fmt.Sprintf("Entry id '%s' already exists in pack '%s'.", ne.ID, ref.packID)}
				}
				pack.Entries[packIdx[ne.ID]] = ne
				s.entriesByID[ne.ID] = entryRef{packID: pid, entry: ne}
				updated++
			} else {
				packIdx[ne.ID] = len(pack.Entries)
				pack.Entries = append(pack.Entries, ne)
				s.entriesByID[ne.ID] = entryRef{packID: pid, entry: ne}
				added++
			}
		}

		if err := s.savePackLocked(pid); err != nil {
			return ImportSummary{}, err
		}
		touched = append(touched, pid)
	}

	if err := s.syncManifestAndSaveLocked(); err != nil {
		return ImportSummary{}, err
	}
	return ImportSummary{
		Added:        added,
		Updated:      updated,
		Packs:        touched,
		TotalEntries: len(s.entriesByID),
	}, nil
}
