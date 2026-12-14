package sysupdatemigrate

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/hosttest"
	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/sys"
)

// makeTree mirrors the old python _make_tree: local transfers
// (feature -> file pattern) against a file:// remote whose SHA256SUMS
// lists remote, plus a dummy detached signature the fake gpgv accepts.
func makeTree(t *testing.T, remote []string, local map[string]string, enabled []string) (etc, lib, rel string) {
	t.Helper()
	root := t.TempDir()
	etc = filepath.Join(root, "etc", "sysupdate.d")
	lib = filepath.Join(root, "usr", "lib", "sysupdate.d")
	rel = filepath.Join(root, "release")
	for _, d := range []string{etc, lib, rel} {
		if err := os.MkdirAll(d, 0o755); err != nil {
			t.Fatal(err)
		}
	}
	var sums strings.Builder
	for _, name := range remote {
		fmt.Fprintf(&sums, "%064d *%s\n", 0, name)
	}
	write(t, filepath.Join(rel, "SHA256SUMS"), sums.String())
	write(t, filepath.Join(rel, "SHA256SUMS.gpg"), "sig")
	i := 0
	for feature, pattern := range local {
		write(t, filepath.Join(lib, fmt.Sprintf("%d-%s.transfer", 10+i, feature)),
			fmt.Sprintf("[Transfer]\nFeatures=%s\n\n[Source]\nType=url-file\nPath=file://%s/\nMatchPattern=%s\n", feature, rel, pattern))
		i++
	}
	for _, name := range enabled {
		if err := os.Mkdir(filepath.Join(etc, name+".feature.d"), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	return etc, lib, rel
}

func write(t *testing.T, path, body string) {
	t.Helper()
	if err := os.WriteFile(path, []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
}

// run executes Main against etc/lib with gpgv answering verifies.
func run(t *testing.T, etc, lib string, verifies bool) *hosttest.Host {
	t.Helper()
	h := hosttest.New(map[string]string{
		"SYSUPDATE_ETC_DIR":       etc,
		"SYSUPDATE_LIB_DIR":       etc + ":" + lib,
		"BLUEFIN_IMPORT_KEYRING":  "/keyring.pgp",
		"SYSUPDATE_FETCH_TIMEOUT": "5",
	}, func(argv []string) (string, int) {
		if argv[0] == "gpgv" {
			if verifies {
				return "", 0
			}
			return "", 1
		}
		return "", 127
	})
	if code := Main(h.Host, nil); code != 0 {
		t.Fatalf("exit %d\nstdout %q\nstderr %q", code, h.Out, h.Err)
	}
	return h
}

func exists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

func TestDroppedFromRemoteIsArchivedThoughLocalTransferExists(t *testing.T) {
	// The stalled node still ships the homebrew transfer locally; only the
	// remote release dropped it.
	etc, lib, _ := makeTree(t,
		[]string{"k0s_1.2.raw.zst", "bluefin_1.2.raw"},
		map[string]string{"k0s": "k0s_@v.raw.zst", "homebrew": "homebrew_@v.raw.zst"},
		[]string{"k0s", "homebrew"})
	h := run(t, etc, lib, true)
	if !exists(filepath.Join(etc, "homebrew.feature.d.disabled")) {
		t.Errorf("homebrew not archived\nstdout %q", h.Out)
	}
	if !exists(filepath.Join(etc, "k0s.feature.d")) {
		t.Errorf("k0s archived\nstdout %q", h.Out)
	}
	if !strings.Contains(h.Out.String(), "not in the release manifest") {
		t.Errorf("log %q", h.Out)
	}
}

func TestFeatureWithoutLocalTransferIsArchived(t *testing.T) {
	etc, lib, _ := makeTree(t, nil, nil, []string{"homebrew"})
	run(t, etc, lib, true)
	if !exists(filepath.Join(etc, "homebrew.feature.d.disabled")) {
		t.Error("homebrew not archived")
	}
}

func TestUnreachableManifestLeavesFeaturesAlone(t *testing.T) {
	etc, lib, rel := makeTree(t, nil,
		map[string]string{"homebrew": "homebrew_@v.raw.zst"}, []string{"homebrew"})
	for _, name := range []string{"SHA256SUMS", "SHA256SUMS.gpg"} {
		if err := os.Remove(filepath.Join(rel, name)); err != nil {
			t.Fatal(err)
		}
	}
	run(t, etc, lib, true)
	if !exists(filepath.Join(etc, "homebrew.feature.d")) {
		t.Error("offline archived a working feature")
	}
}

func TestNonManifestLeavesFeaturesAlone(t *testing.T) {
	// A 200 response that is not a SHA256SUMS (a captive portal or proxy
	// error page) must never archive a working feature: it is treated as
	// unreachable.
	etc, lib, rel := makeTree(t, nil,
		map[string]string{"homebrew": "homebrew_@v.raw.zst"}, []string{"homebrew"})
	write(t, filepath.Join(rel, "SHA256SUMS"), "<html><title>Captive Login</title></html>\n")
	run(t, etc, lib, true)
	if !exists(filepath.Join(etc, "homebrew.feature.d")) {
		t.Error("a non-manifest 200 archived a working feature")
	}
}

func TestUnverifiedManifestLeavesFeaturesAlone(t *testing.T) {
	// The manifest lacks the feature, but its signature does not verify
	// against the keyring: a proxy must not be able to archive opt-ins.
	etc, lib, _ := makeTree(t, []string{"other_1.raw"},
		map[string]string{"homebrew": "homebrew_@v.raw.zst"}, []string{"homebrew"})
	h := run(t, etc, lib, false)
	if !exists(filepath.Join(etc, "homebrew.feature.d")) {
		t.Error("unverified manifest archived a working feature")
	}
	if !strings.Contains(h.Err.String(), "does not verify") {
		t.Errorf("stderr %q", h.Err)
	}
}

func TestUnsignedManifestLeavesFeaturesAlone(t *testing.T) {
	etc, lib, rel := makeTree(t, nil,
		map[string]string{"homebrew": "homebrew_@v.raw.zst"}, []string{"homebrew"})
	if err := os.Remove(filepath.Join(rel, "SHA256SUMS.gpg")); err != nil {
		t.Fatal(err)
	}
	run(t, etc, lib, true)
	if !exists(filepath.Join(etc, "homebrew.feature.d")) {
		t.Error("unsigned manifest archived a working feature")
	}
}

func TestIdempotentOnRerun(t *testing.T) {
	etc, lib, _ := makeTree(t, nil, nil, []string{"homebrew"})
	run(t, etc, lib, true)
	h := run(t, etc, lib, true)
	if !exists(filepath.Join(etc, "homebrew.feature.d.disabled")) {
		t.Error("archive gone on rerun")
	}
	if exists(filepath.Join(etc, "homebrew.feature.d.disabled.disabled")) {
		t.Error("double-archived on rerun")
	}
	if !strings.Contains(h.Out.String(), "no deprecated sysupdate features found") {
		t.Errorf("log %q", h.Out)
	}
}

func TestNoOrphanedFeatureIsNoop(t *testing.T) {
	etc, lib, _ := makeTree(t,
		[]string{"k0s_1.raw.zst", "homebrew_1.raw.zst"},
		map[string]string{"k0s": "k0s_@v.raw.zst", "homebrew": "homebrew_@v.raw.zst"},
		[]string{"k0s", "homebrew"})
	h := run(t, etc, lib, true)
	for _, name := range []string{"k0s", "homebrew"} {
		if !exists(filepath.Join(etc, name+".feature.d")) {
			t.Errorf("%s archived", name)
		}
	}
	if !strings.Contains(h.Out.String(), "no deprecated sysupdate features found") {
		t.Errorf("log %q", h.Out)
	}
}

func TestMissingEtcDirectoryIsNoop(t *testing.T) {
	root := t.TempDir()
	lib := filepath.Join(root, "usr", "lib", "sysupdate.d")
	if err := os.MkdirAll(lib, 0o755); err != nil {
		t.Fatal(err)
	}
	h := run(t, filepath.Join(root, "does-not-exist"), lib, true)
	if !strings.Contains(h.Out.String(), "nothing to do") {
		t.Errorf("log %q", h.Out)
	}
}

func TestExistingArchiveIsNotClobbered(t *testing.T) {
	etc, lib, _ := makeTree(t, nil, nil, []string{"homebrew"})
	if err := os.Mkdir(filepath.Join(etc, "homebrew.feature.d.disabled"), 0o755); err != nil {
		t.Fatal(err)
	}
	h := run(t, etc, lib, true)
	if !strings.Contains(h.Err.String(), "already archived") {
		t.Errorf("stderr %q", h.Err)
	}
	if exists(filepath.Join(etc, "homebrew.feature.d.disabled", "homebrew.feature.d")) {
		t.Error("existing archive clobbered")
	}
}

func TestFeaturesListAcceptsSpacesAndCommas(t *testing.T) {
	etc, lib, rel := makeTree(t, []string{"x_1.raw"}, nil, []string{"k0s", "homebrew"})
	write(t, filepath.Join(lib, "10-example.transfer"),
		"[Transfer]\nFeatures=k0s, homebrew\n[Source]\nType=url-file\nPath=file://"+rel+"/\nMatchPattern=x_@v.raw\n")
	run(t, etc, lib, true)
	for _, name := range []string{"k0s", "homebrew"} {
		if !exists(filepath.Join(etc, name+".feature.d")) {
			t.Errorf("%s archived", name)
		}
	}
}

func TestArchivedFeatureIsRestoredWhenReleaseShipsItAgain(t *testing.T) {
	etc, lib, _ := makeTree(t, []string{"zfs_1.3.raw.zst"},
		map[string]string{"zfs": "zfs_@v.raw.zst"}, nil)
	if err := os.Mkdir(filepath.Join(etc, "zfs.feature.d.disabled"), 0o755); err != nil {
		t.Fatal(err)
	}
	h := run(t, etc, lib, true)
	if !exists(filepath.Join(etc, "zfs.feature.d")) {
		t.Error("zfs not restored")
	}
	if exists(filepath.Join(etc, "zfs.feature.d.disabled")) {
		t.Error("archive left behind")
	}
	if !strings.Contains(h.Out.String(), "restored") {
		t.Errorf("log %q", h.Out)
	}
}

func TestArchivedFeatureStaysArchivedWhileReleaseLacksIt(t *testing.T) {
	etc, lib, _ := makeTree(t, nil, map[string]string{"zfs": "zfs_@v.raw.zst"}, nil)
	if err := os.Mkdir(filepath.Join(etc, "zfs.feature.d.disabled"), 0o755); err != nil {
		t.Fatal(err)
	}
	run(t, etc, lib, true)
	if !exists(filepath.Join(etc, "zfs.feature.d.disabled")) {
		t.Error("archive removed while release lacks the feature")
	}
	if exists(filepath.Join(etc, "zfs.feature.d")) {
		t.Error("feature restored while release lacks it")
	}
}

func TestManifestFetchedOncePerURL(t *testing.T) {
	var sumsHits, sigHits atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case strings.HasSuffix(r.URL.Path, "SHA256SUMS.gpg"):
			sigHits.Add(1)
			fmt.Fprint(w, "sig")
		case strings.HasSuffix(r.URL.Path, "SHA256SUMS"):
			sumsHits.Add(1)
			fmt.Fprintf(w, "%064d *a_1.raw\n", 0)
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	root := t.TempDir()
	etc := filepath.Join(root, "etc", "sysupdate.d")
	lib := filepath.Join(root, "lib")
	for _, d := range []string{etc, lib} {
		if err := os.MkdirAll(d, 0o755); err != nil {
			t.Fatal(err)
		}
	}
	for _, feature := range []string{"a", "b", "c"} {
		write(t, filepath.Join(lib, "10-"+feature+".transfer"),
			"[Transfer]\nFeatures="+feature+"\n[Source]\nType=url-file\nPath="+srv.URL+"/rel/\nMatchPattern="+feature+"_@v.raw\n")
	}
	if err := os.Mkdir(filepath.Join(etc, "a.feature.d"), 0o755); err != nil {
		t.Fatal(err)
	}
	run(t, etc, lib, true)
	if got := sumsHits.Load(); got != 1 {
		t.Errorf("SHA256SUMS fetched %d times, want 1", got)
	}
	if got := sigHits.Load(); got != 1 {
		t.Errorf("SHA256SUMS.gpg fetched %d times, want 1", got)
	}
	if !exists(filepath.Join(etc, "a.feature.d")) {
		t.Error("a archived although the manifest ships it")
	}
}

func TestManifestRedirectIsFollowed(t *testing.T) {
	// The shipped transfers point at releases/latest/download/, which
	// redirects; the fetch must follow (curl -L did).
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if strings.Contains(r.URL.Path, "/latest/") {
			http.Redirect(w, r, strings.Replace(r.URL.Path, "/latest/", "/v1/", 1), http.StatusFound)
			return
		}
		if strings.HasSuffix(r.URL.Path, "SHA256SUMS.gpg") {
			fmt.Fprint(w, "sig")
			return
		}
		fmt.Fprintf(w, "%064d *other_1.raw\n", 0)
	}))
	defer srv.Close()

	root := t.TempDir()
	etc := filepath.Join(root, "etc", "sysupdate.d")
	lib := filepath.Join(root, "lib")
	for _, d := range []string{etc, lib} {
		if err := os.MkdirAll(d, 0o755); err != nil {
			t.Fatal(err)
		}
	}
	write(t, filepath.Join(lib, "10-homebrew.transfer"),
		"[Transfer]\nFeatures=homebrew\n[Source]\nType=url-file\nPath="+srv.URL+"/latest/\nMatchPattern=homebrew_@v.raw.zst\n")
	if err := os.Mkdir(filepath.Join(etc, "homebrew.feature.d"), 0o755); err != nil {
		t.Fatal(err)
	}
	run(t, etc, lib, true)
	if !exists(filepath.Join(etc, "homebrew.feature.d.disabled")) {
		t.Error("redirected manifest not honoured; feature not archived")
	}
}

func TestFeatureWithTransferInEtcDirIsNotArchived(t *testing.T) {
	etc, lib, rel := makeTree(t, []string{"homebrew_1.raw.zst"}, nil, []string{"homebrew"})
	write(t, filepath.Join(etc, "50-homebrew.transfer"),
		"[Transfer]\nFeatures=homebrew\n\n[Source]\nType=url-file\nPath=file://"+rel+"/\nMatchPattern=homebrew_@v.raw.zst\n")
	run(t, etc, lib, true)
	if !exists(filepath.Join(etc, "homebrew.feature.d")) {
		t.Error("feature with an /etc transfer archived")
	}
}

func TestHigherPrecedenceTransferMasksSameNameBelow(t *testing.T) {
	etc, lib, rel := makeTree(t, []string{"k0s_1.raw.zst"}, nil, []string{"homebrew"})
	body := "[Transfer]\nFeatures=homebrew\n\n[Source]\nType=url-file\nPath=file://" + rel + "/\nMatchPattern=homebrew_@v.raw.zst\n"
	write(t, filepath.Join(etc, "50-homebrew.transfer"), body)
	write(t, filepath.Join(lib, "50-homebrew.transfer"), strings.Replace(body, "homebrew_@v", "k0s_@v", 1))
	// The etc copy wins: its pattern matches nothing remote, so the
	// feature is archived even though the masked lib copy would match.
	run(t, etc, lib, true)
	if !exists(filepath.Join(etc, "homebrew.feature.d.disabled")) {
		t.Error("masked transfer shadowed the higher-precedence one")
	}
}

// TestRealGpgvVerification signs a manifest with a throwaway key and runs
// Main against the real gpgv. Skipped where gpg/gpgv are unavailable (the
// fake-gpgv tests above cover the logic; diskless covers gpgv plumbing).
func TestRealGpgvVerification(t *testing.T) {
	gpg, err1 := exec.LookPath("gpg")
	_, err2 := exec.LookPath("gpgv")
	if err1 != nil || err2 != nil {
		t.Skip("gpg/gpgv not available")
	}
	gnupg := t.TempDir()
	env := append(os.Environ(), "GNUPGHOME="+gnupg)
	keygen := "%no-protection\nKey-Type: eddsa\nKey-Curve: ed25519\nKey-Usage: sign\nName-Real: Test\n%commit\n"
	if err := os.WriteFile(filepath.Join(gnupg, "keygen"), []byte(keygen), 0o600); err != nil {
		t.Fatal(err)
	}
	runCmd := func(args ...string) {
		t.Helper()
		cmd := exec.Command(args[0], args[1:]...)
		cmd.Env = env
		if out, err := cmd.CombinedOutput(); err != nil {
			t.Fatalf("%v: %v\n%s", args, err, out)
		}
	}
	runCmd(gpg, "--batch", "--gen-key", filepath.Join(gnupg, "keygen"))
	keyring := filepath.Join(gnupg, "pubring.gpg")
	f, err := os.Create(keyring)
	if err != nil {
		t.Fatal(err)
	}
	cmd := exec.Command(gpg, "--export")
	cmd.Env = env
	cmd.Stdout = f
	if err := cmd.Run(); err != nil {
		t.Fatal(err)
	}
	f.Close()

	for _, tc := range []struct {
		name     string
		tamper   bool
		archived bool
	}{
		{"signed manifest archives", false, true},
		{"tampered manifest left alone", true, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			etc, lib, rel := makeTree(t, nil,
				map[string]string{"homebrew": "homebrew_@v.raw.zst"}, []string{"homebrew"})
			sums := filepath.Join(rel, "SHA256SUMS")
			runCmd(gpg, "--batch", "--yes", "--detach-sign", "--output", sums+".gpg", sums)
			if tc.tamper {
				var b strings.Builder
				fmt.Fprintf(&b, "%064d *homebrew_1.raw.zst\n", 0)
				write(t, sums, b.String())
			}
			t.Setenv("SYSUPDATE_ETC_DIR", etc)
			t.Setenv("SYSUPDATE_LIB_DIR", etc+":"+lib)
			t.Setenv("BLUEFIN_IMPORT_KEYRING", keyring)
			if code := Main(sys.New(), nil); code != 0 {
				t.Fatalf("exit %d", code)
			}
			archived := exists(filepath.Join(etc, "homebrew.feature.d.disabled"))
			if archived != tc.archived {
				t.Errorf("archived %v, want %v", archived, tc.archived)
			}
		})
	}
}
