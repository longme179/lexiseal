package main

import (
	"fmt"
	"strings"
	"unicode"
)

// foldRuneMap maps precomposed Latin-extended & Vietnamese runes to ASCII base runes.
var foldRuneMap = map[rune]rune{
	// Latin-1 Supplement
	'À': 'A', 'Á': 'A', 'Â': 'A', 'Ã': 'A', 'Ä': 'A', 'Å': 'A',
	'È': 'E', 'É': 'E', 'Ê': 'E', 'Ë': 'E',
	'Ì': 'I', 'Í': 'I', 'Î': 'I', 'Ï': 'I',
	'Ð': 'D', 'Ñ': 'N',
	'Ò': 'O', 'Ó': 'O', 'Ô': 'O', 'Õ': 'O', 'Ö': 'O', 'Ø': 'O',
	'Ù': 'U', 'Ú': 'U', 'Û': 'U', 'Ü': 'U',
	'Ý': 'Y',
	'à': 'a', 'á': 'a', 'â': 'a', 'ã': 'a', 'ä': 'a', 'å': 'a',
	'è': 'e', 'é': 'e', 'ê': 'e', 'ë': 'e',
	'ì': 'i', 'í': 'i', 'î': 'i', 'ï': 'i',
	'ð': 'd', 'ñ': 'n',
	'ò': 'o', 'ó': 'o', 'ô': 'o', 'õ': 'o', 'ö': 'o', 'ø': 'o',
	'ù': 'u', 'ú': 'u', 'û': 'u', 'ü': 'u',
	'ý': 'y', 'ÿ': 'y',

	// Latin Extended-A / Extended-B (Vietnamese & common European)
	'Ā': 'A', 'ā': 'a', 'Ă': 'A', 'ă': 'a', 'Ą': 'A', 'ą': 'a',
	'Ć': 'C', 'ć': 'c', 'Ĉ': 'C', 'ĉ': 'c', 'Ċ': 'C', 'ċ': 'c', 'Č': 'C', 'č': 'c',
	'Ď': 'D', 'ď': 'd', 'Đ': 'D', 'đ': 'd',
	'Ē': 'E', 'ē': 'e', 'Ĕ': 'E', 'ĕ': 'e', 'Ė': 'E', 'ė': 'e', 'Ę': 'E', 'ę': 'e', 'Ě': 'E', 'ě': 'e',
	'Ĝ': 'G', 'ĝ': 'g', 'Ğ': 'G', 'ğ': 'g', 'Ġ': 'G', 'ġ': 'g', 'Ģ': 'G', 'ģ': 'g',
	'Ĥ': 'H', 'ĥ': 'h', 'Ħ': 'H', 'ħ': 'h',
	'Ĩ': 'I', 'ĩ': 'i', 'Ī': 'I', 'ī': 'i', 'Ĭ': 'I', 'ĭ': 'i', 'Į': 'I', 'į': 'i', 'İ': 'I', 'ı': 'i',
	'Ĵ': 'J', 'ĵ': 'j',
	'Ķ': 'K', 'ķ': 'k',
	'Ĺ': 'L', 'ĺ': 'l', 'Ļ': 'L', 'ļ': 'l', 'Ľ': 'L', 'ľ': 'l', 'Ŀ': 'L', 'ŀ': 'l', 'Ł': 'L', 'ł': 'l',
	'Ń': 'N', 'ń': 'n', 'Ņ': 'N', 'ņ': 'n', 'Ň': 'N', 'ň': 'n',
	'Ō': 'O', 'ō': 'o', 'Ŏ': 'O', 'ŏ': 'o', 'Ő': 'O', 'ő': 'o',
	'Ơ': 'O', 'ơ': 'o',
	'Ŕ': 'R', 'ŕ': 'r', 'Ŗ': 'R', 'ŗ': 'r', 'Ř': 'R', 'ř': 'r',
	'Ś': 'S', 'ś': 's', 'Ŝ': 'S', 'ŝ': 's', 'Ş': 'S', 'ş': 's', 'Š': 'S', 'š': 's',
	'Ţ': 'T', 'ţ': 't', 'Ť': 'T', 'ť': 't', 'Ŧ': 'T', 'ŧ': 't',
	'Ũ': 'U', 'ũ': 'u', 'Ū': 'U', 'ū': 'u', 'Ŭ': 'U', 'ŭ': 'u', 'Ů': 'U', 'ů': 'u', 'Ű': 'U', 'ű': 'u', 'Ų': 'U', 'ų': 'u',
	'Ư': 'U', 'ư': 'u',
	'Ŵ': 'W', 'ŵ': 'w', 'Ŷ': 'Y', 'ŷ': 'y', 'Ÿ': 'Y',
	'Ź': 'Z', 'ź': 'z', 'Ż': 'Z', 'ż': 'z', 'Ž': 'Z', 'ž': 'z',
	'Ǎ': 'A', 'ǎ': 'a', 'Ǐ': 'I', 'ǐ': 'i', 'Ǒ': 'O', 'ǒ': 'o', 'Ǔ': 'U', 'ǔ': 'u',

	// Latin Extended Additional (Vietnamese tonal vowels U+1E00..U+1EFF)
	'Ạ': 'A', 'ạ': 'a', 'Ả': 'A', 'ả': 'a',
	'Ấ': 'A', 'ấ': 'a', 'Ầ': 'A', 'ầ': 'a', 'Ẩ': 'A', 'ẩ': 'a', 'Ẫ': 'A', 'ẫ': 'a', 'Ậ': 'A', 'ậ': 'a',
	'Ắ': 'A', 'ắ': 'a', 'Ằ': 'A', 'ằ': 'a', 'Ẳ': 'A', 'ẳ': 'a', 'Ẵ': 'A', 'ẵ': 'a', 'Ặ': 'A', 'ặ': 'a',
	'Ẹ': 'E', 'ẹ': 'e', 'Ẻ': 'E', 'ẻ': 'e', 'Ẽ': 'E', 'ẽ': 'e',
	'Ế': 'E', 'ế': 'e', 'Ề': 'E', 'ề': 'e', 'Ể': 'E', 'ể': 'e', 'Ễ': 'E', 'ễ': 'e', 'Ệ': 'E', 'ệ': 'e',
	'Ỉ': 'I', 'ỉ': 'i', 'Ị': 'I', 'ị': 'i',
	'Ọ': 'O', 'ọ': 'o', 'Ỏ': 'O', 'ỏ': 'o',
	'Ố': 'O', 'ố': 'o', 'Ồ': 'O', 'ồ': 'o', 'Ổ': 'O', 'ổ': 'o', 'Ỗ': 'O', 'ỗ': 'o', 'Ộ': 'O', 'ộ': 'o',
	'Ớ': 'O', 'ớ': 'o', 'Ờ': 'O', 'ờ': 'o', 'Ở': 'O', 'ở': 'o', 'Ỡ': 'O', 'ỡ': 'o', 'Ợ': 'O', 'ợ': 'o',
	'Ụ': 'U', 'ụ': 'u', 'Ủ': 'U', 'ủ': 'u',
	'Ứ': 'U', 'ứ': 'u', 'Ừ': 'U', 'ừ': 'u', 'Ử': 'U', 'ử': 'u', 'Ữ': 'U', 'ữ': 'u', 'Ự': 'U', 'ự': 'u',
	'Ỳ': 'Y', 'ỳ': 'y', 'Ỵ': 'Y', 'ỵ': 'y', 'Ỷ': 'Y', 'ỷ': 'y', 'Ỹ': 'Y', 'ỹ': 'y',
}

// composePair maps (baseRune, combiningMark) -> precomposed NFC rune.
var composePair = map[[2]rune]rune{
	// Circumflex U+0302
	{'A', '\u0302'}: 'Â', {'a', '\u0302'}: 'â',
	{'E', '\u0302'}: 'Ê', {'e', '\u0302'}: 'ê',
	{'O', '\u0302'}: 'Ô', {'o', '\u0302'}: 'ô',
	// Breve U+0306
	{'A', '\u0306'}: 'Ă', {'a', '\u0306'}: 'ă',
	// Horn U+031B
	{'O', '\u031B'}: 'Ơ', {'o', '\u031B'}: 'ơ',
	{'U', '\u031B'}: 'Ư', {'u', '\u031B'}: 'ư',
	// Tone marks on plain vowels
	{'A', '\u0300'}: 'À', {'A', '\u0301'}: 'Á', {'A', '\u0303'}: 'Ã', {'A', '\u0309'}: 'Ả', {'A', '\u0323'}: 'Ạ',
	{'a', '\u0300'}: 'à', {'a', '\u0301'}: 'á', {'a', '\u0303'}: 'ã', {'a', '\u0309'}: 'ả', {'a', '\u0323'}: 'ạ',
	{'E', '\u0300'}: 'È', {'E', '\u0301'}: 'É', {'E', '\u0303'}: 'Ẽ', {'E', '\u0309'}: 'Ẻ', {'E', '\u0323'}: 'Ẹ',
	{'e', '\u0300'}: 'è', {'e', '\u0301'}: 'é', {'e', '\u0303'}: 'ẽ', {'e', '\u0309'}: 'ẻ', {'e', '\u0323'}: 'ẹ',
	{'I', '\u0300'}: 'Ì', {'I', '\u0301'}: 'Í', {'I', '\u0303'}: 'Ĩ', {'I', '\u0309'}: 'Ỉ', {'I', '\u0323'}: 'Ị',
	{'i', '\u0300'}: 'ì', {'i', '\u0301'}: 'í', {'i', '\u0303'}: 'ĩ', {'i', '\u0309'}: 'ỉ', {'i', '\u0323'}: 'ị',
	{'O', '\u0300'}: 'Ò', {'O', '\u0301'}: 'Ó', {'O', '\u0303'}: 'Õ', {'O', '\u0309'}: 'Ỏ', {'O', '\u0323'}: 'Ọ',
	{'o', '\u0300'}: 'ò', {'o', '\u0301'}: 'ó', {'o', '\u0303'}: 'õ', {'o', '\u0309'}: 'ỏ', {'o', '\u0323'}: 'ọ',
	{'U', '\u0300'}: 'Ù', {'U', '\u0301'}: 'Ú', {'U', '\u0303'}: 'Ũ', {'U', '\u0309'}: 'Ủ', {'U', '\u0323'}: 'Ụ',
	{'u', '\u0300'}: 'ù', {'u', '\u0301'}: 'ú', {'u', '\u0303'}: 'ũ', {'u', '\u0309'}: 'ủ', {'u', '\u0323'}: 'ụ',
	{'Y', '\u0300'}: 'Ỳ', {'Y', '\u0301'}: 'Ý', {'Y', '\u0303'}: 'Ỹ', {'Y', '\u0309'}: 'Ỷ', {'Y', '\u0323'}: 'Ỵ',
	{'y', '\u0300'}: 'ỳ', {'y', '\u0301'}: 'ý', {'y', '\u0303'}: 'ỹ', {'y', '\u0309'}: 'ỷ', {'y', '\u0323'}: 'ỵ',
	// Tone marks on Â/Ă/Ê/Ô/Ơ/Ư
	{'Â', '\u0300'}: 'Ầ', {'Â', '\u0301'}: 'Ấ', {'Â', '\u0303'}: 'Ẫ', {'Â', '\u0309'}: 'Ẩ', {'Â', '\u0323'}: 'Ậ',
	{'â', '\u0300'}: 'ầ', {'â', '\u0301'}: 'ấ', {'â', '\u0303'}: 'ẫ', {'â', '\u0309'}: 'ẩ', {'â', '\u0323'}: 'ậ',
	{'Ă', '\u0300'}: 'Ằ', {'Ă', '\u0301'}: 'Ắ', {'Ă', '\u0303'}: 'Ẵ', {'Ă', '\u0309'}: 'Ẳ', {'Ă', '\u0323'}: 'Ặ',
	{'ă', '\u0300'}: 'ằ', {'ă', '\u0301'}: 'ắ', {'ă', '\u0303'}: 'ẵ', {'ă', '\u0309'}: 'ẳ', {'ă', '\u0323'}: 'ặ',
	{'Ê', '\u0300'}: 'Ề', {'Ê', '\u0301'}: 'Ế', {'Ê', '\u0303'}: 'Ễ', {'Ê', '\u0309'}: 'Ể', {'Ê', '\u0323'}: 'Ệ',
	{'ê', '\u0300'}: 'ề', {'ê', '\u0301'}: 'ế', {'ê', '\u0303'}: 'ễ', {'ê', '\u0309'}: 'ể', {'ê', '\u0323'}: 'ệ',
	{'Ô', '\u0300'}: 'Ồ', {'Ô', '\u0301'}: 'Ố', {'Ô', '\u0303'}: 'Ỗ', {'Ô', '\u0309'}: 'Ổ', {'Ô', '\u0323'}: 'Ộ',
	{'ô', '\u0300'}: 'ồ', {'ô', '\u0301'}: 'ố', {'ô', '\u0303'}: 'ỗ', {'ô', '\u0309'}: 'ổ', {'ô', '\u0323'}: 'ộ',
	{'Ơ', '\u0300'}: 'Ờ', {'Ơ', '\u0301'}: 'Ớ', {'Ơ', '\u0303'}: 'Ỡ', {'Ơ', '\u0309'}: 'Ở', {'Ơ', '\u0323'}: 'Ợ',
	{'ơ', '\u0300'}: 'ờ', {'ơ', '\u0301'}: 'ớ', {'ơ', '\u0303'}: 'ỡ', {'ơ', '\u0309'}: 'ở', {'ơ', '\u0323'}: 'ợ',
	{'Ư', '\u0300'}: 'Ừ', {'Ư', '\u0301'}: 'Ứ', {'Ư', '\u0303'}: 'Ữ', {'Ư', '\u0309'}: 'Ử', {'Ư', '\u0323'}: 'Ự',
	{'ư', '\u0300'}: 'ừ', {'ư', '\u0301'}: 'ứ', {'ư', '\u0303'}: 'ữ', {'ư', '\u0309'}: 'ử', {'ư', '\u0323'}: 'ự',
}

func isCombiningMark(r rune) bool {
	return (r >= 0x0300 && r <= 0x036F) || unicode.Is(unicode.Mn, r)
}

func isZeroWidth(r rune) bool {
	return r == '\u200B' || r == '\u200C' || r == '\u200D' || r == '\uFEFF'
}

func normalizeTypographyRune(r rune) rune {
	switch r {
	case '\u2013', '\u2014': // en-dash, em-dash
		return '-'
	case '\u2018', '\u2019': // curly single quotes
		return '\''
	case '\u201C', '\u201D': // curly double quotes
		return '"'
	case '\u00A0': // NBSP
		return ' '
	default:
		return r
	}
}

// NormalizeNFC trims surrounding whitespace and composes NFD Vietnamese base+combining sequences into NFC.
func NormalizeNFC(s string) string {
	s = strings.TrimSpace(s)
	if s == "" {
		return ""
	}
	runes := []rune(s)
	out := make([]rune, 0, len(runes))
	for i := 0; i < len(runes); i++ {
		r := runes[i]
		if isZeroWidth(r) {
			continue
		}
		if len(out) > 0 && isCombiningMark(r) {
			if composed, ok := composePair[[2]rune{out[len(out)-1], r}]; ok {
				out[len(out)-1] = composed
				continue
			}
			if i+1 < len(runes) && (runes[i+1] == '\u0302' || runes[i+1] == '\u0306' || runes[i+1] == '\u031B') {
				if mid, ok := composePair[[2]rune{out[len(out)-1], runes[i+1]}]; ok {
					if composed, ok2 := composePair[[2]rune{mid, r}]; ok2 {
						out[len(out)-1] = composed
						i++
						continue
					}
				}
			}
		}
		out = append(out, r)
	}
	return strings.TrimSpace(string(out))
}

// FoldText normalizes typography, folds Vietnamese/Latin-extended diacritics (including đ/Đ -> d),
// strips combining marks & zero-width chars, lowercases, and collapses whitespace.
func FoldText(s string) string {
	if s == "" {
		return ""
	}
	var b strings.Builder
	b.Grow(len(s))
	inSpace := true
	for _, r := range s {
		if isZeroWidth(r) || isCombiningMark(r) {
			continue
		}
		r = normalizeTypographyRune(r)
		if mapped, ok := foldRuneMap[r]; ok {
			r = mapped
		}
		if unicode.IsSpace(r) {
			if !inSpace {
				b.WriteByte(' ')
				inSpace = true
			}
			continue
		}
		inSpace = false
		b.WriteRune(unicode.ToLower(r))
	}
	return strings.TrimSpace(b.String())
}

// CleanFold strips wrapping/separator punctuation from a folded string so
// "(BẢN CHÍNH)" -> "ban chinh" and "People's Committee" -> "people s committee".
func CleanFold(folded string) string {
	if folded == "" {
		return ""
	}
	var b strings.Builder
	b.Grow(len(folded))
	inSpace := true
	for _, r := range folded {
		switch r {
		case '(', ')', '[', ']', ':', '.', ',', ';', '!', '?', '"', '\'', '-', '/':
			if !inSpace {
				b.WriteByte(' ')
				inSpace = true
			}
		default:
			if unicode.IsSpace(r) {
				if !inSpace {
					b.WriteByte(' ')
					inSpace = true
				}
			} else {
				inSpace = false
				b.WriteRune(r)
			}
		}
	}
	return strings.TrimSpace(b.String())
}

// HasVietnameseDiacritics returns true if s contains đ/Đ, Vietnamese precomposed vowels, or combining marks.
func HasVietnameseDiacritics(s string) bool {
	for _, r := range s {
		if r == 'đ' || r == 'Đ' || isCombiningMark(r) {
			return true
		}
		if _, ok := foldRuneMap[r]; ok {
			return true
		}
	}
	return false
}

// Tokenize splits folded text into lowercase alphanumeric word tokens.
func Tokenize(folded string) []string {
	var tokens []string
	var cur strings.Builder
	for _, r := range folded {
		if (r >= 'a' && r <= 'z') || (r >= '0' && r <= '9') {
			cur.WriteRune(r)
		} else if cur.Len() > 0 {
			tokens = append(tokens, cur.String())
			cur.Reset()
		}
	}
	if cur.Len() > 0 {
		tokens = append(tokens, cur.String())
	}
	return tokens
}

// NormalizeTags normalizes tags to deduplicated lowercase slugs.
func NormalizeTags(raw []string) []string {
	seen := make(map[string]bool)
	out := make([]string, 0, len(raw))
	for _, item := range raw {
		folded := FoldText(item)
		if folded == "" {
			continue
		}
		var b strings.Builder
		lastDash := false
		for _, r := range folded {
			if (r >= 'a' && r <= 'z') || (r >= '0' && r <= '9') {
				b.WriteRune(r)
				lastDash = false
			} else if (r == '-' || r == '_' || r == ' ') && b.Len() > 0 && !lastDash {
				b.WriteByte('-')
				lastDash = true
			}
		}
		slug := strings.Trim(b.String(), "-")
		if slug != "" && !seen[slug] {
			seen[slug] = true
			out = append(out, slug)
		}
	}
	return out
}

// SlugifyID generates a globally unique slug ID from prefix and text.
func SlugifyID(prefix, text string, existing map[string]struct{}) string {
	toks := Tokenize(FoldText(text))
	if len(toks) > 6 {
		toks = toks[:6]
	}
	body := "entry"
	if len(toks) > 0 {
		body = strings.Join(toks, "-")
	}
	candidate := prefix + "-" + body
	if len(candidate) > 120 {
		candidate = candidate[:120]
	}
	if _, exists := existing[candidate]; !exists {
		return candidate
	}
	base := candidate
	if len(base) > 110 {
		base = base[:110]
	}
	for idx := 2; ; idx++ {
		next := fmt.Sprintf("%s-%d", base, idx)
		if _, exists := existing[next]; !exists {
			return next
		}
	}
}
