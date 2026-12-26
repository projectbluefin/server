package sys

import (
	"os"
	"path/filepath"
	"testing"
)

func TestScanUKIsAndHasUKI(t *testing.T) {
	boot := t.TempDir()
	linux := filepath.Join(boot, "EFI", "Linux")
	if err := os.MkdirAll(linux, 0o755); err != nil {
		t.Fatal(err)
	}
	files := []string{
		"bluefin-server-26.12.1+3-0.efi",
		"bluefin-server-26.12.2+0-3.efi",
		"bluefin-server_mainline-26.12.3+0.efi",
		"bluefin-server_mainline-26.12.4.efi",
		"unrelated.efi",
	}
	for _, f := range files {
		if err := os.WriteFile(filepath.Join(linux, f), nil, 0o644); err != nil {
			t.Fatal(err)
		}
	}

	got := ScanUKIs(boot)
	if len(got) != 4 {
		t.Fatalf("got %d UKIs (%+v), want 4", len(got), got)
	}
	want := map[string]bool{
		"26.12.1": false,
		"26.12.2": true,
		"26.12.3": true,
		"26.12.4": false,
	}
	for _, u := range got {
		if w, ok := want[u.Version]; !ok || u.NoTriesLeft != w {
			t.Errorf("unexpected UKI %+v", u)
		}
	}
	if !HasUKI(boot, "26.12.3") || !HasUKI(boot, "26.12.4") || HasUKI(boot, "26.12.9") {
		t.Errorf("HasUKI mismatch")
	}
}
