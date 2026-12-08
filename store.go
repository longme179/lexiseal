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
	"runtime"
	"sort"
	"strings"
	"sync"
	"time"
)

const (
	OriginRepoDefault   = "repo_default"
	OriginUser          = "user"
	DefaultUserPackID   = "user_custom"
	DefaultUserPackName = "Mục từ người dùng (User Custom)"
)

var (
	packIDRe  = regexp.MustCompile(`^[a-z0-9][a-z0-9_-]{0,63}$`)
	entryIDRe = regexp.MustCompile(`^[^\s/\\]{1,128}$`)

	windowsReservedNames = map[string]bool{
		"con": true, "prn": true, "aux": true, "nul": true,
		"com1": true, "com2": true, "com3": true, "com4": true, "com5": true,
		"com6": true, "com7": true, "com8": true, "com9": true,
		"lpt1": true, "lpt2": true, "lpt3": true, "lpt4": true, "lpt5": true,
		"lpt6": true, "lpt7": true, "lpt8": true, "lpt9": true,
	}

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
		"id", "pack_id", "vi", "en", "doc_types", "tags",
		"form_variant", "doc_year", "form_code", "direction_origin", "status", "notes", "source",
	}
)

type ValidationError struct{ Msg string }

func (e *ValidationError) Error() string { return e.Msg }

type NotFoundError struct{ Msg string }

func (e *NotFoundError) Error() string { return e.Msg }

type ConflictError struct{ Msg string }

func (e *ConflictError) Error() string { return e.Msg }

type Occurrence struct {
	DocTypes    []string `json:"doc_types"`
	FormVariant string   `json:"form_variant"`
	FormCode    string   `json:"form_code"`
	DocYear     string   `json:"doc_year"`
	Status      string   `json:"status"`
	Source      string   `json:"source"`
	Notes       string   `json:"notes"`
}

type Entry struct {
	ID              string       `json:"id"`
	VI              string       `json:"vi"`
	EN              string       `json:"en"`
	DocTypes        []string     `json:"doc_types"`
	Tags            []string     `json:"tags"`
	FormVariant     string       `json:"form_variant"`
	DocYear         string       `json:"doc_year"`
	FormCode        string       `json:"form_code"`
	DirectionOrigin string       `json:"direction_origin"`
	Status          string       `json:"status"`
	Notes           string       `json:"notes"`
	Source          string       `json:"source"`
	Occurrences     []Occurrence `json:"occurrences"`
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

type OverridesFile struct {
	DisabledDefaults     []string `json:"disabled_defaults"`
	DisabledDefaultPacks []string `json:"disabled_default_packs"`
}

type SearchResult struct {
	Entry
	PackID      string `json:"pack_id"`
	PackName    string `json:"pack_name"`
	Origin      string `json:"origin"`
	Disabled    bool   `json:"disabled"`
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
	Origin      string   `json:"origin"`
}

type OSPaths struct {
	Windows string `json:"windows"`
	MacOS   string `json:"macos"`
	Linux   string `json:"linux"`
}

type StorageInfo struct {
	Mode        string  `json:"mode"`
	UserDataDir string  `json:"user_data_dir"`
	OSPaths     OSPaths `json:"os_paths"`
}

type MetaResponse struct {
	SchemaVersion        string      `json:"schema_version"`
	TotalEntries         int         `json:"total_entries"`
	Packs                []MetaPack  `json:"packs"`
	DocTypes             []string    `json:"doc_types"`
	Tags                 []string    `json:"tags"`
	Statuses             []string    `json:"statuses"`
	Directions           []string    `json:"directions"`
	DisabledDefaults     []string    `json:"disabled_defaults"`
	DisabledDefaultPacks []string    `json:"disabled_default_packs"`
	Storage              StorageInfo `json:"storage"`
}

type ImportSummary struct {
	Added        int      `json:"added"`
	Updated      int      `json:"updated"`
	Skipped      int      `json:"skipped"`
	Packs        []string `json:"packs"`
	TotalEntries int      `json:"total_entries"`
}

type TogglePayload struct {
	EntryID  string `json:"entry_id"`
	PackID   string `json:"pack_id"`
	Disabled bool   `json:"disabled"`
	ResetAll bool   `json:"reset_all"`
}

type searchIndex struct {
	viFold     string
	enFold     string
	viClean    string
	enClean    string
	viNFCLower string
	enNFCLower string
	viTokens   map[string]bool
	enTokens   map[string]bool
	tagsSet    map[string]bool
	docSet     map[string]bool
}

type entryRef struct {
	packID string
	origin string
	entry  Entry
	idx    searchIndex
}

type DictStore struct {
	dbDir                string
	manifestPath         string
	packsDir             string
	userDir              string
	userManifestPath     string
	userPacksDir         string
	overridesPath        string
	mu                   sync.RWMutex
	repoManifest         Manifest
	userManifest         Manifest
	packOrder            []string
	packs                map[string]*PackFile
	packOrigin           map[string]string
	repoPackIDs          map[string]bool
	entriesByID          map[string]entryRef
	disabledDefaults     map[string]bool
	disabledDefaultPacks map[string]bool
}

func buildSearchIndex(e Entry) searchIndex {
	viFold := FoldText(e.VI)
	enFold := FoldText(e.EN)
	viClean := CleanFold(viFold)
	enClean := CleanFold(enFold)

	viToks := Tokenize(viClean)
	viSet := make(map[string]bool, len(viToks))
	for _, t := range viToks {
		viSet[t] = true
	}

	enToks := Tokenize(enClean)
	enSet := make(map[string]bool, len(enToks))
	for _, t := range enToks {
		enSet[t] = true
	}

	tagsSet := make(map[string]bool, len(e.Tags))
	for _, tg := range e.Tags {
		tagsSet[tg] = true
	}

	docSet := make(map[string]bool, len(e.DocTypes))
	for _, dt := range e.DocTypes {
		docSet[dt] = true
	}

	return searchIndex{
		viFold:     viFold,
		enFold:     enFold,
		viClean:    viClean,
		enClean:    enClean,
		viNFCLower: strings.ToLower(e.VI),
		enNFCLower: strings.ToLower(e.EN),
		viTokens:   viSet,
		enTokens:   enSet,
		tagsSet:    tagsSet,
		docSet:     docSet,
	}
}

func NewDictStore(dbDir, userDir string) (*DictStore, error) {
	absDB, err := filepath.Abs(dbDir)
	if err != nil {
		return nil, err
	}
	var absUser string
	if strings.TrimSpace(userDir) == "" {
		absUser = filepath.Join(absDB, "user-data")
	} else {
		absUser, err = filepath.Abs(userDir)
		if err != nil {
			return nil, err
		}
	}
	s := &DictStore{
		dbDir:                absDB,
		manifestPath:         filepath.Join(absDB, "manifest.json"),
		packsDir:             filepath.Join(absDB, "packs"),
		userDir:              absUser,
		userManifestPath:     filepath.Join(absUser, "manifest.json"),
		userPacksDir:         filepath.Join(absUser, "packs"),
		overridesPath:        filepath.Join(absUser, "overrides.json"),
		packs:                make(map[string]*PackFile),
		packOrigin:           make(map[string]string),
		repoPackIDs:          make(map[string]bool),
		entriesByID:          make(map[string]entryRef),
		disabledDefaults:     make(map[string]bool),
		disabledDefaultPacks: make(map[string]bool),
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

func validatePackIDInDir(packsDir, packID string) (string, error) {
	pid := NormalizeNFC(packID)
	if !packIDRe.MatchString(pid) {
		return "", &ValidationError{Msg: fmt.Sprintf("Invalid pack_id '%s'. Must match ^[a-z0-9][a-z0-9_-]{0,63}$.", packID)}
	}
	base := strings.ToLower(strings.TrimSuffix(pid, ".json"))
	if windowsReservedNames[base] {
		return "", &ValidationError{Msg: fmt.Sprintf("Invalid pack_id '%s': reserved OS filename.", packID)}
	}
	candidate := filepath.Clean(filepath.Join(packsDir, pid+".json"))
	if !isSubPath(packsDir, candidate) {
		return "", &ValidationError{Msg: fmt.Sprintf("Unsafe pack path for '%s'.", packID)}
	}
	return candidate, nil
}

func (s *DictStore) ValidatePackID(packID string) (string, error) {
	return validatePackIDInDir(s.packsDir, packID)
}

func resolveManifestPackFileInDir(baseDir, packsDir, packID, relFile string) (string, error) {
	if _, err := validatePackIDInDir(packsDir, packID); err != nil {
		return "", err
	}
	rel := strings.ReplaceAll(NormalizeNFC(relFile), "\\", "/")
	if rel == "" || strings.HasPrefix(rel, "/") || strings.Contains(rel, "..") {
		return "", &ValidationError{Msg: fmt.Sprintf("Unsafe pack file path '%s'.", relFile)}
	}
	candidate := filepath.Clean(filepath.Join(baseDir, filepath.FromSlash(rel)))
	if !isSubPath(packsDir, candidate) {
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

	var renameErr error
	attempts := 1
	if runtime.GOOS == "windows" {
		attempts = 3
	}
	for i := 0; i < attempts; i++ {
		renameErr = os.Rename(tmpName, targetPath)
		if renameErr == nil {
			return nil
		}
		if i+1 < attempts {
			time.Sleep(15 * time.Millisecond)
		}
	}
	_ = os.Remove(tmpName)
	return renameErr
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

func parsePipeOrComma(s string) []string {
	sep := ","
	if strings.Contains(s, "|") {
		sep = "|"
	}
	return strings.Split(s, sep)
}

func normalizeOccurrences(raw []Occurrence) []Occurrence {
	if len(raw) == 0 {
		return []Occurrence{}
	}
	out := make([]Occurrence, 0, len(raw))
	for _, o := range raw {
		st := NormalizeNFC(o.Status)
		if st == "" {
			st = "corpus"
		}
		out = append(out, Occurrence{
			DocTypes:    normalizeDocTypes(o.DocTypes),
			FormVariant: NormalizeNFC(o.FormVariant),
			FormCode:    NormalizeNFC(o.FormCode),
			DocYear:     NormalizeNFC(o.DocYear),
			Status:      st,
			Source:      NormalizeNFC(o.Source),
			Notes:       NormalizeNFC(o.Notes),
		})
	}
	return out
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
		Tags:            NormalizeTags(raw.Tags),
		FormVariant:     NormalizeNFC(raw.FormVariant),
		DocYear:         NormalizeNFC(raw.DocYear),
		FormCode:        NormalizeNFC(raw.FormCode),
		DirectionOrigin: dir,
		Status:          status,
		Notes:           NormalizeNFC(raw.Notes),
		Source:          NormalizeNFC(raw.Source),
		Occurrences:     normalizeOccurrences(raw.Occurrences),
	}, nil
}

func loadLayerPacks(
	manifestPath, baseDir, packsDir, origin string,
	tolerateCorruption bool,
	loadedPacks map[string]*PackFile,
	packOrder *[]string,
	packOrigin map[string]string,
	entriesByID map[string]entryRef,
) (Manifest, error) {
	rawManifest, err := os.ReadFile(manifestPath)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return Manifest{SchemaVersion: "1.0", Packs: []ManifestPack{}}, nil
		}
		return Manifest{}, err
	}
	var manifest Manifest
	if err := json.Unmarshal(rawManifest, &manifest); err != nil {
		if tolerateCorruption {
			fmt.Fprintf(os.Stderr, "Warning: corrupted user manifest %s (%v); ignoring.\n", manifestPath, err)
			return Manifest{SchemaVersion: "1.0", Packs: []ManifestPack{}}, nil
		}
		return Manifest{}, err
	}
	if NormalizeNFC(manifest.SchemaVersion) == "" {
		manifest.SchemaVersion = "1.0"
	}

	for _, pm := range manifest.Packs {
		pid := NormalizeNFC(pm.ID)
		relFile := pm.File
		if relFile == "" {
			relFile = "packs/" + pid + ".json"
		}
		packPath, err := resolveManifestPackFileInDir(baseDir, packsDir, pid, relFile)
		if err != nil {
			if tolerateCorruption {
				fmt.Fprintf(os.Stderr, "Warning: skipping invalid user pack %q (%v).\n", pid, err)
				continue
			}
			return Manifest{}, err
		}
		if _, exists := loadedPacks[pid]; exists {
			continue
		}
		*packOrder = append(*packOrder, pid)
		packOrigin[pid] = origin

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
			if tolerateCorruption {
				fmt.Fprintf(os.Stderr, "Warning: unreadable user pack %s (%v); using empty pack.\n", packPath, err)
				loadedPacks[pid] = &PackFile{PackID: pid, Name: pid, Entries: []Entry{}}
				continue
			}
			return Manifest{}, err
		}

		var pf PackFile
		if err := json.Unmarshal(rawPack, &pf); err != nil {
			if tolerateCorruption {
				fmt.Fprintf(os.Stderr, "Warning: corrupted user pack %s (%v); falling back to empty pack.\n", packPath, err)
				loadedPacks[pid] = &PackFile{PackID: pid, Name: pid, Entries: []Entry{}}
				continue
			}
			return Manifest{}, err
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
				if tolerateCorruption {
					fmt.Fprintf(os.Stderr, "Warning: skipping invalid user entry in %s (%v).\n", pid, err)
					continue
				}
				return Manifest{}, err
			}
			if _, dup := entriesByID[ne.ID]; dup {
				if tolerateCorruption {
					fmt.Fprintf(os.Stderr, "Warning: skipping duplicate user entry id '%s'.\n", ne.ID)
					continue
				}
				return Manifest{}, &ValidationError{Msg: fmt.Sprintf("Duplicate entry id '%s' across packs.", ne.ID)}
			}
			entriesByID[ne.ID] = entryRef{packID: pid, origin: origin, entry: ne, idx: buildSearchIndex(ne)}
			normEntries = append(normEntries, ne)
		}
		loadedPacks[pid] = &PackFile{PackID: pid, Name: name, Entries: normEntries}
	}
	return manifest, nil
}

func (s *DictStore) Reload() error {
	s.mu.Lock()
	defer s.mu.Unlock()

	loadedPacks := make(map[string]*PackFile)
	var packOrder []string
	packOrigin := make(map[string]string)
	entriesByID := make(map[string]entryRef)

	repoManifest, err := loadLayerPacks(
		s.manifestPath, s.dbDir, s.packsDir, OriginRepoDefault,
		false, loadedPacks, &packOrder, packOrigin, entriesByID,
	)
	if err != nil {
		return err
	}

	repoPackIDs := make(map[string]bool)
	for pid := range loadedPacks {
		repoPackIDs[pid] = true
	}

	userManifest, err := loadLayerPacks(
		s.userManifestPath, s.userDir, s.userPacksDir, OriginUser,
		true, loadedPacks, &packOrder, packOrigin, entriesByID,
	)
	if err != nil {
		return err
	}

	disabledDefaults := make(map[string]bool)
	disabledDefaultPacks := make(map[string]bool)
	if rawOv, err := os.ReadFile(s.overridesPath); err == nil {
		var ov OverridesFile
		if err := json.Unmarshal(rawOv, &ov); err != nil {
			fmt.Fprintf(os.Stderr, "Warning: corrupted overrides file %s (%v); falling back to empty overrides.\n", s.overridesPath, err)
		} else {
			for _, id := range ov.DisabledDefaults {
				if v := NormalizeNFC(id); v != "" {
					disabledDefaults[v] = true
				}
			}
			for _, pid := range ov.DisabledDefaultPacks {
				if v := NormalizeNFC(pid); v != "" {
					disabledDefaultPacks[v] = true
				}
			}
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		fmt.Fprintf(os.Stderr, "Warning: unreadable overrides file %s (%v); falling back to empty overrides.\n", s.overridesPath, err)
	}

	s.repoManifest = repoManifest
	s.userManifest = userManifest
	s.packOrder = packOrder
	s.packs = loadedPacks
	s.packOrigin = packOrigin
	s.repoPackIDs = repoPackIDs
	s.entriesByID = entriesByID
	s.disabledDefaults = disabledDefaults
	s.disabledDefaultPacks = disabledDefaultPacks
	return nil
}

func (s *DictStore) saveUserPackLocked(packID string) error {
	if s.repoPackIDs[packID] {
		return &ValidationError{Msg: fmt.Sprintf("Cannot write to immutable repo_default pack '%s'.", packID)}
	}
	packPath, err := validatePackIDInDir(s.userPacksDir, packID)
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

func (s *DictStore) syncUserManifestAndSaveLocked() error {
	metaByID := make(map[string]ManifestPack, len(s.userManifest.Packs))
	for _, pm := range s.userManifest.Packs {
		metaByID[NormalizeNFC(pm.ID)] = pm
	}
	newPacks := make([]ManifestPack, 0)
	for _, pid := range s.packOrder {
		if s.packOrigin[pid] != OriginUser {
			continue
		}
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
		if len(dts) == 0 && existing.DocTypes != nil {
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
	if s.userManifest.SchemaVersion == "" {
		s.userManifest.SchemaVersion = "1.0"
	}
	s.userManifest.Packs = newPacks
	return atomicWriteJSON(s.userManifestPath, s.userManifest)
}

func sortedMapKeys(m map[string]bool) []string {
	out := make([]string, 0, len(m))
	for k, v := range m {
		if v {
			out = append(out, k)
		}
	}
	sort.Strings(out)
	return out
}

func (s *DictStore) saveOverridesLocked() error {
	ov := OverridesFile{
		DisabledDefaults:     sortedMapKeys(s.disabledDefaults),
		DisabledDefaultPacks: sortedMapKeys(s.disabledDefaultPacks),
	}
	return atomicWriteJSON(s.overridesPath, ov)
}

func (s *DictStore) isEntryDisabledLocked(packID, origin, entryID string) bool {
	if origin != OriginRepoDefault {
		return false
	}
	return s.disabledDefaultPacks[packID] || s.disabledDefaults[entryID]
}

func (s *DictStore) ToggleDefault(payload TogglePayload) (OverridesFile, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	if payload.ResetAll {
		s.disabledDefaults = make(map[string]bool)
		s.disabledDefaultPacks = make(map[string]bool)
	} else if eid := NormalizeNFC(payload.EntryID); eid != "" {
		ref, ok := s.entriesByID[eid]
		if !ok || ref.origin != OriginRepoDefault {
			return OverridesFile{}, &NotFoundError{Msg: fmt.Sprintf("Repo default entry '%s' not found.", eid)}
		}
		if payload.Disabled {
			s.disabledDefaults[eid] = true
		} else {
			delete(s.disabledDefaults, eid)
		}
	} else if pid := NormalizeNFC(payload.PackID); pid != "" {
		if !s.repoPackIDs[pid] {
			return OverridesFile{}, &NotFoundError{Msg: fmt.Sprintf("Repo default pack '%s' not found.", pid)}
		}
		if payload.Disabled {
			s.disabledDefaultPacks[pid] = true
		} else {
			delete(s.disabledDefaultPacks, pid)
		}
	} else {
		return OverridesFile{}, &ValidationError{Msg: "Specify entry_id, pack_id, or reset_all."}
	}

	if err := s.saveOverridesLocked(); err != nil {
		return OverridesFile{}, err
	}
	return OverridesFile{
		DisabledDefaults:     sortedMapKeys(s.disabledDefaults),
		DisabledDefaultPacks: sortedMapKeys(s.disabledDefaultPacks),
	}, nil
}

func (s *DictStore) GetMeta() MetaResponse {
	s.mu.RLock()
	defer s.mu.RUnlock()

	descByID := make(map[string]string, len(s.repoManifest.Packs)+len(s.userManifest.Packs))
	for _, pm := range s.repoManifest.Packs {
		descByID[NormalizeNFC(pm.ID)] = NormalizeNFC(pm.Description)
	}
	for _, pm := range s.userManifest.Packs {
		descByID[NormalizeNFC(pm.ID)] = NormalizeNFC(pm.Description)
	}
	allDTs := make(map[string]bool)
	allTags := make(map[string]bool)
	packsOut := make([]MetaPack, 0, len(s.packOrder))

	for _, pid := range s.packOrder {
		pack := s.packs[pid]
		pDTSet := make(map[string]bool)
		for _, e := range pack.Entries {
			for _, dt := range e.DocTypes {
				pDTSet[dt] = true
				allDTs[dt] = true
			}
			for _, tg := range e.Tags {
				allTags[tg] = true
			}
		}
		pDTs := sortedMapKeys(pDTSet)
		packsOut = append(packsOut, MetaPack{
			ID:          pid,
			Name:        pack.Name,
			Description: descByID[pid],
			Count:       len(pack.Entries),
			DocTypes:    pDTs,
			Origin:      s.packOrigin[pid],
		})
	}

	sv := s.repoManifest.SchemaVersion
	if sv == "" {
		sv = "1.0"
	}
	return MetaResponse{
		SchemaVersion:        sv,
		TotalEntries:         len(s.entriesByID),
		Packs:                packsOut,
		DocTypes:             sortedMapKeys(allDTs),
		Tags:                 sortedMapKeys(allTags),
		Statuses:             append([]string(nil), validStatuses...),
		Directions:           []string{"auto", "vi-en", "en-vi"},
		DisabledDefaults:     sortedMapKeys(s.disabledDefaults),
		DisabledDefaultPacks: sortedMapKeys(s.disabledDefaultPacks),
		Storage: StorageInfo{
			Mode:        "local-server",
			UserDataDir: s.userDir,
			OSPaths: OSPaths{
				Windows: `%APPDATA%\lexiseal\user-data\`,
				MacOS:   `~/Library/Application Support/lexiseal/user-data/`,
				Linux:   `~/.config/lexiseal/user-data/`,
			},
		},
	}
}

func scoreIndexedField(
	qFold, qClean, qNFCLower string,
	qTokens []string,
	tFold, tClean, tNFCLower string,
	tTokens map[string]bool,
) (int, float64, bool) {
	if tFold == "" && tClean == "" {
		return 0, 0, false
	}
	if tFold == qFold {
		exact := 0.5
		if tNFCLower == qNFCLower {
			exact = 1.0
		}
		return 4, exact, true
	}
	if qClean != "" && tClean == qClean {
		return 4, 0.0, true
	}
	if strings.HasPrefix(tFold, qFold) || (qClean != "" && strings.HasPrefix(tClean, qClean)) {
		return 3, -float64(len(tClean)), true
	}
	if len(qTokens) > 0 {
		allPresent := true
		for _, qt := range qTokens {
			if !tTokens[qt] {
				allPresent = false
				break
			}
		}
		if allPresent {
			return 2, -float64(len(tClean)), true
		}
	}
	if strings.Contains(tFold, qFold) || (qClean != "" && strings.Contains(tClean, qClean)) {
		return 1, -float64(len(tClean)), true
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

func (s *DictStore) Search(q, direction, docType, packID, status, tag string, includeDisabled bool, limit int) (SearchResponse, error) {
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

	qCleanRaw := NormalizeNFC(q)
	qFold := FoldText(qCleanRaw)
	qClean := CleanFold(qFold)
	qNFCLower := strings.ToLower(qCleanRaw)
	qTokens := Tokenize(qClean)
	dtFilter := NormalizeNFC(docType)
	packFilter := NormalizeNFC(packID)
	statusFilter := NormalizeNFC(status)
	var tagFilter string
	if tgs := NormalizeTags([]string{tag}); len(tgs) > 0 {
		tagFilter = tgs[0]
	}
	diacriticsInQ := HasVietnameseDiacritics(qCleanRaw)

	s.mu.RLock()
	defer s.mu.RUnlock()

	var scored []scoredItem
	for _, pid := range s.packOrder {
		if packFilter != "" && pid != packFilter {
			continue
		}
		pack := s.packs[pid]
		origin := s.packOrigin[pid]
		for _, entry := range pack.Entries {
			disabled := s.isEntryDisabledLocked(pid, origin, entry.ID)
			if disabled && !includeDisabled {
				continue
			}
			ref := s.entriesByID[entry.ID]
			if dtFilter != "" && !ref.idx.docSet[dtFilter] {
				continue
			}
			if statusFilter != "" && entry.Status != statusFilter {
				continue
			}
			if tagFilter != "" && !ref.idx.tagsSet[tagFilter] {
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
					viFold:     ref.idx.viFold,
					id:         entry.ID,
					res: SearchResult{
						Entry:       entry,
						PackID:      pid,
						PackName:    pack.Name,
						Origin:      origin,
						Disabled:    disabled,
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
				viTier, viSub, viOK = scoreIndexedField(
					qFold, qClean, qNFCLower, qTokens,
					ref.idx.viFold, ref.idx.viClean, ref.idx.viNFCLower, ref.idx.viTokens,
				)
			}
			if direction == "auto" || direction == "en-vi" {
				enTier, enSub, enOK = scoreIndexedField(
					qFold, qClean, qNFCLower, qTokens,
					ref.idx.enFold, ref.idx.enClean, ref.idx.enNFCLower, ref.idx.enTokens,
				)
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
				viFold:     ref.idx.viFold,
				id:         entry.ID,
				res: SearchResult{
					Entry:       entry,
					PackID:      pid,
					PackName:    pack.Name,
					Origin:      origin,
					Disabled:    disabled,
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
		Query:     qCleanRaw,
		Direction: direction,
		Total:     total,
		Results:   results,
	}, nil
}

type EntryPayload struct {
	PackID          string       `json:"pack_id"`
	ID              string       `json:"id"`
	VI              string       `json:"vi"`
	EN              string       `json:"en"`
	DocTypes        []string     `json:"doc_types"`
	Tags            []string     `json:"tags"`
	FormVariant     string       `json:"form_variant"`
	DocYear         string       `json:"doc_year"`
	FormCode        string       `json:"form_code"`
	DirectionOrigin string       `json:"direction_origin"`
	Status          string       `json:"status"`
	Notes           string       `json:"notes"`
	Source          string       `json:"source"`
	Occurrences     []Occurrence `json:"occurrences"`
}

func (s *DictStore) ensureUserPackLocked(pid, name string) *PackFile {
	if pack, exists := s.packs[pid]; exists {
		return pack
	}
	if name == "" {
		if pid == DefaultUserPackID {
			name = DefaultUserPackName
		} else {
			name = pid
		}
	}
	pack := &PackFile{PackID: pid, Name: name, Entries: []Entry{}}
	s.packs[pid] = pack
	s.packOrder = append(s.packOrder, pid)
	s.packOrigin[pid] = OriginUser
	return pack
}

func (s *DictStore) hasActivePairLocked(vi, en, excludeID string) (string, bool) {
	for id, ref := range s.entriesByID {
		if id == excludeID {
			continue
		}
		if ref.entry.VI == vi && ref.entry.EN == en {
			if ref.origin == OriginUser || !s.isEntryDisabledLocked(ref.packID, ref.origin, id) {
				return id, true
			}
		}
	}
	return "", false
}

func (s *DictStore) CreateEntry(payload EntryPayload) (SearchResult, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	pid := NormalizeNFC(payload.PackID)
	if pid == "" || s.repoPackIDs[pid] {
		pid = DefaultUserPackID
	}
	if _, err := validatePackIDInDir(s.userPacksDir, pid); err != nil {
		return SearchResult{}, err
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
		Tags:            payload.Tags,
		FormVariant:     payload.FormVariant,
		DocYear:         payload.DocYear,
		FormCode:        payload.FormCode,
		DirectionOrigin: payload.DirectionOrigin,
		Status:          payload.Status,
		Notes:           payload.Notes,
		Source:          payload.Source,
		Occurrences:     payload.Occurrences,
	}, pid, existingIDs)
	if err != nil {
		return SearchResult{}, err
	}
	if _, dup := s.entriesByID[entry.ID]; dup {
		return SearchResult{}, &ConflictError{Msg: fmt.Sprintf("Entry id '%s' already exists.", entry.ID)}
	}
	if dupID, dupPair := s.hasActivePairLocked(entry.VI, entry.EN, ""); dupPair {
		return SearchResult{}, &ConflictError{Msg: fmt.Sprintf("Entry pair (%q, %q) already exists as '%s'.", entry.VI, entry.EN, dupID)}
	}

	pack := s.ensureUserPackLocked(pid, "")
	pack.Entries = append(pack.Entries, entry)
	s.entriesByID[entry.ID] = entryRef{packID: pid, origin: OriginUser, entry: entry, idx: buildSearchIndex(entry)}
	if err := s.saveUserPackLocked(pid); err != nil {
		return SearchResult{}, err
	}
	if err := s.syncUserManifestAndSaveLocked(); err != nil {
		return SearchResult{}, err
	}
	return SearchResult{Entry: entry, PackID: pid, PackName: pack.Name, Origin: OriginUser}, nil
}

func (s *DictStore) UpdateEntry(entryID string, rawMap map[string]json.RawMessage) (SearchResult, error) {
	eid := NormalizeNFC(entryID)
	s.mu.Lock()
	defer s.mu.Unlock()

	ref, exists := s.entriesByID[eid]
	if !exists {
		return SearchResult{}, &NotFoundError{Msg: fmt.Sprintf("Entry '%s' not found.", eid)}
	}
	if ref.origin == OriginRepoDefault {
		return SearchResult{}, &ValidationError{
			Msg: "Repo default entries are immutable. Use POST /api/defaults/toggle to disable or hide them.",
		}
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
	if s.repoPackIDs[newPID] {
		return SearchResult{}, &ValidationError{
			Msg: fmt.Sprintf("Cannot move user entry into immutable repo_default pack '%s'.", newPID),
		}
	}
	if _, err := validatePackIDInDir(s.userPacksDir, newPID); err != nil {
		return SearchResult{}, err
	}
	s.ensureUserPackLocked(newPID, "")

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
				merged.DocTypes = parsePipeOrComma(dtStr)
			}
		}
	}
	if raw, ok := rawMap["tags"]; ok {
		var tgs []string
		if err := json.Unmarshal(raw, &tgs); err == nil {
			merged.Tags = tgs
		} else {
			var tgStr string
			if err := json.Unmarshal(raw, &tgStr); err == nil {
				merged.Tags = parsePipeOrComma(tgStr)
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
	if raw, ok := rawMap["occurrences"]; ok {
		_ = json.Unmarshal(raw, &merged.Occurrences)
	}
	merged.ID = eid

	updated, err := normalizeEntry(merged, newPID, nil)
	if err != nil {
		return SearchResult{}, err
	}
	if dupID, dupPair := s.hasActivePairLocked(updated.VI, updated.EN, eid); dupPair {
		return SearchResult{}, &ConflictError{Msg: fmt.Sprintf("Entry pair (%q, %q) already exists as '%s'.", updated.VI, updated.EN, dupID)}
	}

	if newPID == oldPID {
		entries := s.packs[oldPID].Entries
		for i := range entries {
			if entries[i].ID == eid {
				entries[i] = updated
				break
			}
		}
		s.entriesByID[eid] = entryRef{packID: oldPID, origin: OriginUser, entry: updated, idx: buildSearchIndex(updated)}
		if err := s.saveUserPackLocked(oldPID); err != nil {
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
		s.entriesByID[eid] = entryRef{packID: newPID, origin: OriginUser, entry: updated, idx: buildSearchIndex(updated)}
		if err := s.saveUserPackLocked(oldPID); err != nil {
			return SearchResult{}, err
		}
		if err := s.saveUserPackLocked(newPID); err != nil {
			return SearchResult{}, err
		}
	}

	if err := s.syncUserManifestAndSaveLocked(); err != nil {
		return SearchResult{}, err
	}
	return SearchResult{Entry: updated, PackID: newPID, PackName: s.packs[newPID].Name, Origin: OriginUser}, nil
}

func (s *DictStore) DeleteEntry(entryID string) (map[string]string, error) {
	eid := NormalizeNFC(entryID)
	s.mu.Lock()
	defer s.mu.Unlock()

	ref, exists := s.entriesByID[eid]
	if !exists {
		return nil, &NotFoundError{Msg: fmt.Sprintf("Entry '%s' not found.", eid)}
	}
	if ref.origin == OriginRepoDefault {
		return nil, &ValidationError{
			Msg: "Repo default entries are immutable. Use POST /api/defaults/toggle to disable or hide them.",
		}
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
	if err := s.saveUserPackLocked(pid); err != nil {
		return nil, err
	}
	if err := s.syncUserManifestAndSaveLocked(); err != nil {
		return nil, err
	}
	return map[string]string{"deleted": eid, "pack_id": pid, "vi": ref.entry.VI}, nil
}

type BundleExport struct {
	SchemaVersion string         `json:"schema_version"`
	Packs         []PackFile     `json:"packs"`
	Overrides     *OverridesFile `json:"overrides,omitempty"`
}

func (s *DictStore) ExportJSON(packID string) (any, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()

	sv := s.repoManifest.SchemaVersion
	if sv == "" {
		sv = "2.0"
	}

	if packID == "user" {
		packs := make([]PackFile, 0)
		for _, pid := range s.packOrder {
			if s.packOrigin[pid] != OriginUser {
				continue
			}
			p := s.packs[pid]
			packs = append(packs, PackFile{PackID: pid, Name: p.Name, Entries: append([]Entry(nil), p.Entries...)})
		}
		ov := OverridesFile{
			DisabledDefaults:     sortedMapKeys(s.disabledDefaults),
			DisabledDefaultPacks: sortedMapKeys(s.disabledDefaultPacks),
		}
		return BundleExport{SchemaVersion: sv, Packs: packs, Overrides: &ov}, nil
	}

	if packID == "" || packID == "all" {
		packs := make([]PackFile, 0, len(s.packOrder))
		for _, pid := range s.packOrder {
			p := s.packs[pid]
			packs = append(packs, PackFile{PackID: pid, Name: p.Name, Entries: append([]Entry(nil), p.Entries...)})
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
	if packID == "user" {
		for _, pid := range s.packOrder {
			if s.packOrigin[pid] == OriginUser {
				targetIDs = append(targetIDs, pid)
			}
		}
	} else if packID != "" && packID != "all" {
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
				strings.Join(e.Tags, "|"),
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

func mergeEntries(existing, incoming Entry) Entry {
	existing.DocTypes = normalizeDocTypes(append(append([]string(nil), existing.DocTypes...), incoming.DocTypes...))
	existing.Tags = NormalizeTags(append(append([]string(nil), existing.Tags...), incoming.Tags...))
	if len(incoming.Occurrences) > 0 {
		existing.Occurrences = normalizeOccurrences(append(append([]Occurrence(nil), existing.Occurrences...), incoming.Occurrences...))
	}
	if statusRank[incoming.Status] > statusRank[existing.Status] {
		existing.Status = incoming.Status
	}
	if existing.DocYear == "" {
		existing.DocYear = incoming.DocYear
	}
	if existing.FormCode == "" {
		existing.FormCode = incoming.FormCode
	}
	if existing.Notes == "" {
		existing.Notes = incoming.Notes
	}
	return existing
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
	var incomingOverrides *OverridesFile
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
			PackID    string         `json:"pack_id"`
			ID        string         `json:"id"`
			Name      string         `json:"name"`
			Entries   []Entry        `json:"entries"`
			Overrides *OverridesFile `json:"overrides"`
			Packs     []struct {
				PackID  string  `json:"pack_id"`
				ID      string  `json:"id"`
				Name    string  `json:"name"`
				Entries []Entry `json:"entries"`
			} `json:"packs"`
		}
		if err := json.Unmarshal(trimmed, &probe); err != nil {
			return ImportSummary{}, &ValidationError{Msg: fmt.Sprintf("Invalid JSON: %v", err)}
		}
		incomingOverrides = probe.Overrides
		if probe.Packs != nil {
			for _, p := range probe.Packs {
				pid := NormalizeNFC(p.PackID)
				if pid == "" {
					pid = NormalizeNFC(p.ID)
				}
				if _, err := validatePackIDInDir(s.userPacksDir, pid); err != nil {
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
			if pid == "" {
				pid = DefaultUserPackID
			}
			if _, err := validatePackIDInDir(s.userPacksDir, pid); err != nil {
				return ImportSummary{}, err
			}
			name := NormalizeNFC(probe.Name)
			if name == "" {
				name = pid
			}
			incoming[pid] = &incomingPack{name: name, entries: probe.Entries}
			incomingOrder = append(incomingOrder, pid)
		} else if incomingOverrides == nil {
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
			if pid == "" {
				pid = DefaultUserPackID
			}
			if _, err := validatePackIDInDir(s.userPacksDir, pid); err != nil {
				return ImportSummary{}, err
			}
			addIncoming(pid, pid, Entry{
				ID:              getCol(row, "id"),
				VI:              getCol(row, "vi"),
				EN:              getCol(row, "en"),
				DocTypes:        parsePipeOrComma(getCol(row, "doc_types")),
				Tags:            parsePipeOrComma(getCol(row, "tags")),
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

	if len(incoming) == 0 && incomingOverrides == nil {
		return ImportSummary{}, &ValidationError{Msg: "No packs or entries found to import."}
	}

	s.mu.Lock()
	defer s.mu.Unlock()

	added := 0
	updated := 0
	skipped := 0
	touchedSet := make(map[string]bool)
	var touched []string

	for _, origPID := range incomingOrder {
		pdata := incoming[origPID]
		isRepoPack := s.repoPackIDs[origPID]
		destPID := origPID
		destName := pdata.name
		if isRepoPack {
			destPID = DefaultUserPackID
			destName = ""
		}

		var pack *PackFile
		if !isRepoPack {
			pack = s.ensureUserPackLocked(destPID, destName)
			if destName != "" && destName != destPID {
				pack.Name = destName
			}
			if mode == "replace" {
				for _, oldE := range pack.Entries {
					delete(s.entriesByID, oldE.ID)
				}
				pack.Entries = []Entry{}
			}
		}

		existingIDs := make(map[string]struct{}, len(s.entriesByID))
		for k := range s.entriesByID {
			existingIDs[k] = struct{}{}
		}

		for _, rawE := range pdata.entries {
			ne, err := normalizeEntry(rawE, destPID, existingIDs)
			if err != nil {
				return ImportSummary{}, err
			}
			existingIDs[ne.ID] = struct{}{}

			if ref, dup := s.entriesByID[ne.ID]; dup {
				if ref.origin == OriginRepoDefault {
					skipped++
					continue
				}
				if ref.packID != destPID {
					return ImportSummary{}, &ConflictError{Msg: fmt.Sprintf("Entry id '%s' already exists in pack '%s'.", ne.ID, ref.packID)}
				}
				merged := mergeEntries(ref.entry, ne)
				upack := s.packs[destPID]
				for i := range upack.Entries {
					if upack.Entries[i].ID == ne.ID {
						upack.Entries[i] = merged
						break
					}
				}
				s.entriesByID[ne.ID] = entryRef{packID: destPID, origin: OriginUser, entry: merged, idx: buildSearchIndex(merged)}
				updated++
				if !touchedSet[destPID] {
					touchedSet[destPID] = true
					touched = append(touched, destPID)
				}
				continue
			}

			// Dedup by (vi, en) pair
			if dupID, dupPair := s.hasActivePairLocked(ne.VI, ne.EN, ""); dupPair {
				dupRef := s.entriesByID[dupID]
				if dupRef.origin == OriginRepoDefault {
					skipped++
					continue
				}
				if dupRef.packID == destPID {
					merged := mergeEntries(dupRef.entry, ne)
					upack := s.packs[destPID]
					for i := range upack.Entries {
						if upack.Entries[i].ID == dupID {
							upack.Entries[i] = merged
							break
						}
					}
					s.entriesByID[dupID] = entryRef{packID: destPID, origin: OriginUser, entry: merged, idx: buildSearchIndex(merged)}
					updated++
					if !touchedSet[destPID] {
						touchedSet[destPID] = true
						touched = append(touched, destPID)
					}
					continue
				}
				skipped++
				continue
			}

			upack := s.ensureUserPackLocked(destPID, destName)
			upack.Entries = append(upack.Entries, ne)
			s.entriesByID[ne.ID] = entryRef{packID: destPID, origin: OriginUser, entry: ne, idx: buildSearchIndex(ne)}
			added++
			if !touchedSet[destPID] {
				touchedSet[destPID] = true
				touched = append(touched, destPID)
			}
		}

		if touchedSet[destPID] || (!isRepoPack && pack != nil) {
			if err := s.saveUserPackLocked(destPID); err != nil {
				return ImportSummary{}, err
			}
			if !touchedSet[destPID] {
				touchedSet[destPID] = true
				touched = append(touched, destPID)
			}
		}
	}

	if len(touched) > 0 {
		if err := s.syncUserManifestAndSaveLocked(); err != nil {
			return ImportSummary{}, err
		}
	}

	if incomingOverrides != nil {
		if mode == "replace" {
			s.disabledDefaults = make(map[string]bool)
			s.disabledDefaultPacks = make(map[string]bool)
		}
		for _, id := range incomingOverrides.DisabledDefaults {
			if v := NormalizeNFC(id); v != "" {
				s.disabledDefaults[v] = true
			}
		}
		for _, pid := range incomingOverrides.DisabledDefaultPacks {
			if v := NormalizeNFC(pid); v != "" {
				s.disabledDefaultPacks[v] = true
			}
		}
		if err := s.saveOverridesLocked(); err != nil {
			return ImportSummary{}, err
		}
	}

	if touched == nil {
		touched = []string{}
	}
	return ImportSummary{
		Added:        added,
		Updated:      updated,
		Skipped:      skipped,
		Packs:        touched,
		TotalEntries: len(s.entriesByID),
	}, nil
}
