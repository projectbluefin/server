package etcvendor

import (
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"
	"sort"
	"testing"
)

func sum(s string) string {
	b := sha256.Sum256([]byte(s))
	return hex.EncodeToString(b[:])
}

func write(t *testing.T, p, data string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(p, []byte(data), 0o644); err != nil {
		t.Fatal(err)
	}
}

// usrRoot lays down the /usr copy of the sshd drop-in with the given
// content and returns the usr root.
func usrRoot(t *testing.T, dir, content string) string {
	t.Helper()
	usr := filepath.Join(dir, "usr")
	write(t, filepath.Join(usr, sshdUsrPath), content)
	return usr
}

func read(t *testing.T, p string) string {
	t.Helper()
	b, err := os.ReadFile(p)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

func TestSyncRefreshesUnmodifiedSSHDAndRemovesVendorCopies(t *testing.T) {
	dir := t.TempDir()
	etc := filepath.Join(dir, "etc")
	usr := usrRoot(t, dir, "current\n")
	shipped := map[string][]string{
		SSHDPath:                         {sum("older\n"), sum("current\n")},
		"sysctl.d/10-console.conf":       {sum("b\n")},
		"systemd/journald.conf.d/x.conf": {sum("b\n")},
	}
	write(t, filepath.Join(etc, SSHDPath), "older\n")
	write(t, filepath.Join(etc, "sysctl.d/10-console.conf"), "b\n")
	write(t, filepath.Join(etc, "systemd/journald.conf.d/x.conf"), "b\nmine\n")
	write(t, filepath.Join(etc, "missing-sysctl.conf"), "b\n")

	changed, err := Sync(etc, usr, shipped)
	if err != nil {
		t.Fatal(err)
	}
	sort.Strings(changed)
	want := []string{SSHDPath, "sysctl.d/10-console.conf"}
	if len(changed) != len(want) || changed[0] != want[0] || changed[1] != want[1] {
		t.Fatalf("changed %q; want %q", changed, want)
	}
	// The refreshed drop-in is a regular file with the /usr content, so an
	// older image booted as a fallback finds a file it can read.
	p := filepath.Join(etc, SSHDPath)
	if fi, err := os.Lstat(p); err != nil || !fi.Mode().IsRegular() {
		t.Fatalf("refreshed drop-in is not a regular file: %v %v", fi, err)
	}
	if got := read(t, p); got != "current\n" {
		t.Errorf("refreshed drop-in is %q; want the /usr copy", got)
	}
	if _, err := os.Stat(filepath.Join(etc, "sysctl.d/10-console.conf")); !os.IsNotExist(err) {
		t.Errorf("unmodified sysctl copy kept: %v", err)
	}
	if got := read(t, filepath.Join(etc, "systemd/journald.conf.d/x.conf")); got != "b\nmine\n" {
		t.Errorf("operator-edited copy changed to %q", got)
	}

	// A second run on the same boot's layout changes nothing.
	changed, err = Sync(etc, usr, shipped)
	if err != nil {
		t.Fatal(err)
	}
	if len(changed) != 0 {
		t.Errorf("second Sync changed %q; want nothing", changed)
	}
}

func TestSyncCreatesMissingSSHDAndReplacesVendorLink(t *testing.T) {
	dir := t.TempDir()
	usr := usrRoot(t, dir, "current\n")
	shipped := map[string][]string{SSHDPath: {sum("older\n"), sum("current\n")}}

	// Missing, parent directory included (a fresh or diskless /etc).
	etc := filepath.Join(dir, "etc")
	changed, err := Sync(etc, usr, shipped)
	if err != nil {
		t.Fatal(err)
	}
	if len(changed) != 1 || changed[0] != SSHDPath {
		t.Fatalf("changed %q; want [%s]", changed, SSHDPath)
	}
	p := filepath.Join(etc, SSHDPath)
	if fi, err := os.Lstat(p); err != nil || !fi.Mode().IsRegular() {
		t.Fatalf("created drop-in is not a regular file: %v %v", fi, err)
	}
	if got := read(t, p); got != "current\n" {
		t.Errorf("created drop-in is %q; want the /usr copy", got)
	}

	// The link form an earlier version left in /etc, pointing at the /usr
	// copy (both absolute and the relative tmpfiles target), becomes a
	// regular 0644 file with no leftover temp files.
	for _, tc := range []struct {
		name   string
		target string
	}{
		{"abs", filepath.Join(usr, sshdUsrPath)},
		{"rel", "../../../usr/lib/bluefin/sshd_config.d/bluefin-server.conf"},
	} {
		etcLink := filepath.Join(dir, "etc-"+tc.name)
		dst := filepath.Join(etcLink, SSHDPath)
		if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.Symlink(tc.target, dst); err != nil {
			t.Fatal(err)
		}
		changed, err = Sync(etcLink, usr, shipped)
		if err != nil {
			t.Fatalf("%s: %v", tc.name, err)
		}
		if len(changed) != 1 || changed[0] != SSHDPath {
			t.Fatalf("%s: changed %q; want [%s]", tc.name, changed, SSHDPath)
		}
		fi, err := os.Lstat(dst)
		if err != nil || !fi.Mode().IsRegular() {
			t.Fatalf("%s: replaced link is not a regular file: %v %v", tc.name, fi, err)
		}
		if fi.Mode().Perm() != 0o644 {
			t.Errorf("%s: mode is %04o; want 0644", tc.name, fi.Mode().Perm())
		}
		if got := read(t, dst); got != "current\n" {
			t.Errorf("%s: converted link is %q; want the /usr copy", tc.name, got)
		}
		entries, err := os.ReadDir(filepath.Dir(dst))
		if err != nil {
			t.Fatal(err)
		}
		if len(entries) != 1 || entries[0].Name() != "bluefin-server.conf" {
			t.Errorf("%s: unexpected directory entries %v", tc.name, entries)
		}
	}
}

func TestSyncKeepsEditedSSHDAndOperatorsLink(t *testing.T) {
	dir := t.TempDir()
	usr := usrRoot(t, dir, "current\n")
	shipped := map[string][]string{SSHDPath: {sum("older\n"), sum("current\n")}}

	// An operator-edited regular file at SSHDPath stays untouched.
	etc := filepath.Join(dir, "etc")
	write(t, filepath.Join(etc, SSHDPath), "older\n# mine\n")
	changed, err := Sync(etc, usr, shipped)
	if err != nil {
		t.Fatal(err)
	}
	if len(changed) != 0 {
		t.Fatalf("changed %q; want nothing", changed)
	}
	if got := read(t, filepath.Join(etc, SSHDPath)); got != "older\n# mine\n" {
		t.Errorf("operator-edited drop-in changed to %q", got)
	}

	// An operator's own symlink at SSHDPath (pointing elsewhere) stays a
	// symlink and is not overwritten.
	etcLink := filepath.Join(dir, "etc-op-link")
	mine := filepath.Join(dir, "mine.conf")
	write(t, mine, "mine\n")
	dst := filepath.Join(etcLink, SSHDPath)
	if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(mine, dst); err != nil {
		t.Fatal(err)
	}
	changed, err = Sync(etcLink, usr, shipped)
	if err != nil {
		t.Fatal(err)
	}
	if len(changed) != 0 {
		t.Fatalf("operator link: changed %q; want nothing", changed)
	}
	fi, err := os.Lstat(dst)
	if err != nil || fi.Mode().Type() != os.ModeSymlink {
		t.Fatalf("operator link was replaced: %v %v", fi, err)
	}
	if target, err := os.Readlink(dst); err != nil || target != mine {
		t.Errorf("operator link target is %q (%v); want %q", target, err, mine)
	}
}

func TestShippedHashesAreFullSHA256(t *testing.T) {
	for rel, sums := range Shipped {
		if len(sums) == 0 {
			t.Errorf("%s: no hashes", rel)
		}
		for _, s := range sums {
			if b, err := hex.DecodeString(s); err != nil || len(b) != sha256.Size {
				t.Errorf("%s: %q is not a sha256", rel, s)
			}
		}
	}
}
