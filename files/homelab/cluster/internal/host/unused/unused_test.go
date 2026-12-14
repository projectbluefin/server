package unused

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/hosttest"
)

func TestMigrateAppliesThePresetToEachUnitOnce(t *testing.T) {
	stamp := filepath.Join(t.TempDir(), "var", "lib", "bluefin", "disable-unused-migrate.stamp")
	h := hosttest.New(map[string]string{"BLUEFIN_SYSTEMCTL": "sc", "BLUEFIN_DISABLE_UNUSED_STAMP": stamp}, nil)
	if code := Migrate(h.Host, nil); code != 0 {
		t.Fatalf("exit %d: %s", code, h.Err.String())
	}
	var want []string
	for _, u := range Units {
		want = append(want, "sc list-unit-files --no-legend "+u)
		want = append(want, "sc preset --now "+u)
	}
	if got := h.Fake.Calls(); strings.Join(got, "\n") != strings.Join(want, "\n") {
		t.Errorf("calls %q; want %q", got, want)
	}
	for _, c := range h.Fake.Calls() {
		if strings.Contains(c, "preset-all") || strings.Contains(c, " enable") {
			t.Errorf("must only preset its own units: %q", c)
		}
	}
	if _, err := os.Stat(stamp); err != nil {
		t.Errorf("stamp: %v", err)
	}
}

func TestMigrateRetriesNextBootWhenAPresetFails(t *testing.T) {
	stamp := filepath.Join(t.TempDir(), "stamp")
	h := hosttest.New(map[string]string{"BLUEFIN_SYSTEMCTL": "sc", "BLUEFIN_DISABLE_UNUSED_STAMP": stamp}, func(argv []string) (string, int) {
		if len(argv) >= 2 && argv[1] == "preset" && argv[len(argv)-1] == "isnsd.service" {
			return "", 1
		}
		return "", 0
	})
	if code := Migrate(h.Host, nil); code != 0 {
		t.Fatalf("exit %d; want 0 (a failed unit blocks boot blessing)", code)
	}
	if len(h.Fake.Calls()) != len(Units)*2 {
		t.Errorf("a failure must not skip the other units: %q", h.Fake.Calls())
	}
	if _, err := os.Stat(stamp); !os.IsNotExist(err) {
		t.Errorf("stamp written after a failure: %v", err)
	}
}

func TestMigrateSkipsUnitsThatAreNotInstalled(t *testing.T) {
	stamp := filepath.Join(t.TempDir(), "stamp")
	h := hosttest.New(map[string]string{"BLUEFIN_SYSTEMCTL": "sc", "BLUEFIN_DISABLE_UNUSED_STAMP": stamp}, func(argv []string) (string, int) {
		if len(argv) >= 2 && argv[1] == "list-unit-files" && argv[len(argv)-1] == "isnsd.socket" {
			return "", 1
		}
		return "", 0
	})
	if code := Migrate(h.Host, nil); code != 0 {
		t.Fatalf("exit %d: %s", code, h.Err.String())
	}
	for _, c := range h.Fake.Calls() {
		if c == "sc preset --now isnsd.socket" {
			t.Errorf("preset called for a unit that is not installed: %q", h.Fake.Calls())
		}
	}
	for _, u := range Units[1:] {
		if !strings.Contains(strings.Join(h.Fake.Calls(), "\n"), "sc preset --now "+u) {
			t.Errorf("installed unit %s not preset: %q", u, h.Fake.Calls())
		}
	}
	if _, err := os.Stat(stamp); err != nil {
		t.Errorf("stamp: %v", err)
	}
}

func TestMigrateExitsZeroWhenTheStampCannotBeWritten(t *testing.T) {
	// A regular file where the stamp directory should be makes MkdirP fail.
	blocker := filepath.Join(t.TempDir(), "blocker")
	if err := os.WriteFile(blocker, nil, 0o644); err != nil {
		t.Fatal(err)
	}
	stamp := filepath.Join(blocker, "stamp")
	h := hosttest.New(map[string]string{"BLUEFIN_SYSTEMCTL": "sc", "BLUEFIN_DISABLE_UNUSED_STAMP": stamp}, nil)
	if code := Migrate(h.Host, nil); code != 0 {
		t.Fatalf("exit %d; want 0 (a failed unit blocks boot blessing): %s", code, h.Err.String())
	}
	// Stat fails with ENOTDIR here, not IsNotExist; either way no stamp exists.
	if _, err := os.Stat(stamp); err == nil {
		t.Errorf("stamp written after a failure")
	}
}
