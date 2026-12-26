package sys

import (
	"path/filepath"
	"strings"
)

// UKIPrefixes are the filename prefixes for Bluefin Server UKIs in EFI/Linux.
var UKIPrefixes = []string{"bluefin-server-", "bluefin-server_mainline-"}

// UKI describes a single Bluefin Server UKI found in EFI/Linux.
type UKI struct {
	File        string
	Version     string
	NoTriesLeft bool
}

// ScanUKIs returns all Bluefin Server UKIs (LTS and mainline) under
// <bootPath>/EFI/Linux.
func ScanUKIs(bootPath string) []UKI {
	linux := filepath.Join(bootPath, "EFI", "Linux")
	var out []UKI
	for _, prefix := range UKIPrefixes {
		for _, uki := range Glob(linux, prefix+"*.efi") {
			if !Exists(uki) {
				continue
			}
			base := filepath.Base(uki)
			rest := strings.TrimPrefix(base, prefix)
			version, _, _ := strings.Cut(strings.TrimSuffix(rest, ".efi"), "+")
			out = append(out, UKI{
				File:        base,
				Version:     version,
				NoTriesLeft: noTriesLeft(rest),
			})
		}
	}
	return out
}

// HasUKI reports whether any Bluefin Server UKI for version exists under
// <bootPath>/EFI/Linux.
func HasUKI(bootPath, version string) bool {
	for _, u := range ScanUKIs(bootPath) {
		if u.Version == version {
			return true
		}
	}
	return false
}

func noTriesLeft(name string) bool {
	plain, _ := filepath.Match("*+0.efi", name)
	done, _ := filepath.Match("*+0-*.efi", name)
	return plain || done
}
