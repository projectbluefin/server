package updatetesting

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/hosttest"
)

func setupRoot(t *testing.T) string {
	t.Helper()
	root := t.TempDir()
	usr := filepath.Join(root, "usr/lib/sysupdate.d")
	etc := filepath.Join(root, "etc/sysupdate.d")
	k0s := filepath.Join(root, "usr/lib/sysupdate.k0s.d")
	ctk := filepath.Join(root, "usr/lib/sysupdate.nvidia-container-toolkit.d")
	for _, d := range []string{usr, filepath.Join(etc, "zfs.feature.d"), k0s, ctk} {
		if err := os.MkdirAll(d, 0o755); err != nil {
			t.Fatal(err)
		}
	}
	transfer := "[Transfer]\nFeatures=zfs\nVerify=yes\n\n[Source]\nType=url-file\nPath=https://github.com/projectbluefin/server/releases/latest/download/\nMatchPattern=zfs_@v.raw.zst\n\n[Target]\nPath=/var/lib/extensions\n"
	if err := os.WriteFile(filepath.Join(usr, "30-zfs.transfer"), []byte(transfer), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(usr, "zfs.feature"), []byte("[Feature]\nDescription=ZFS\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(etc, "zfs.feature.d/enable.conf"), []byte("[Feature]\nEnabled=true\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(k0s, "70-k0s.transfer"), []byte("[Transfer]\nVerify=yes\n[Source]\nPath=https://example.invalid/\n[Target]\nPath=/var/lib/k0s\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(ctk, "71-ctk.transfer"), []byte("[Transfer]\nVerify=yes\n[Source]\nPath=https://example.invalid/\n[Target]\nPath=/var/lib/nvidia-container-toolkit\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	return root
}

func mockGHCR(t *testing.T, token, version string) (*httptest.Server, *httptest.Server) {
	t.Helper()
	tokSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(ghcrToken{Token: token})
	}))
	t.Cleanup(tokSrv.Close)

	manSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if got := r.Header.Get("Authorization"); got != "Bearer "+token {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		if got := r.Header.Get("Accept"); got != "application/vnd.oci.image.manifest.v1+json" {
			w.WriteHeader(http.StatusNotAcceptable)
			return
		}
		ann := map[string]string{}
		if version != "" {
			ann[ociVersionAnnotation] = version
		}
		_ = json.NewEncoder(w).Encode(ociManifest{Annotations: ann})
	}))
	t.Cleanup(manSrv.Close)
	return tokSrv, manSrv
}

func mockDownload(t *testing.T, statusByPath map[string]int) *httptest.Server {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if code, ok := statusByPath[r.URL.Path]; ok {
			w.WriteHeader(code)
			return
		}
		w.WriteHeader(http.StatusNotFound)
	}))
	t.Cleanup(srv.Close)
	return srv
}

func TestResolvesGHCRTestingAndPreservesFeatures(t *testing.T) {
	tokSrv, manSrv := mockGHCR(t, "test-token", "26.12.4955")
	dlSrv := mockDownload(t, map[string]int{
		"/v26.12.4955/SHA256SUMS": http.StatusFound,
	})

	root := setupRoot(t)
	boot := t.TempDir()
	linux := filepath.Join(boot, "EFI/Linux")
	if err := os.MkdirAll(linux, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(linux, "bluefin-server-26.12.4955+3-0.efi"), nil, 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Join(root, "var/lib/k0s"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "var/lib/k0s/k0s.raw"), nil, 0o644); err != nil {
		t.Fatal(err)
	}

	var calls [][]string
	var seenTransfer, seenFeature, seenDropIn, seenK0s string
	h := hosttest.New(map[string]string{
		"BLUEFIN_ROOT":              root,
		"BLUEFIN_CHANNEL_FILE":      filepath.Join(root, "no-channel"),
		"BLUEFIN_BOOT_PATH":         boot,
		"BLUEFIN_GHCR_TOKEN_URL":    tokSrv.URL,
		"BLUEFIN_GHCR_MANIFEST_URL": manSrv.URL,
		"BLUEFIN_DOWNLOAD_BASE":     dlSrv.URL,
	}, func(argv []string) (string, int) {
		if argv[0] == "systemd-sysupdate" {
			calls = append(calls, argv)
			defs := strings.TrimPrefix(argv[1], "--definitions=")
			if b, err := os.ReadFile(filepath.Join(defs, "30-zfs.transfer")); err == nil {
				seenTransfer = string(b)
			}
			if b, err := os.ReadFile(filepath.Join(defs, "zfs.feature")); err == nil {
				seenFeature = string(b)
			}
			if b, err := os.ReadFile(filepath.Join(defs, "zfs.feature.d/enable.conf")); err == nil {
				seenDropIn = string(b)
			}
			if b, err := os.ReadFile(filepath.Join(defs, "70-k0s.transfer")); err == nil {
				seenK0s = string(b)
			}
		}
		return "", 0
	})

	if code := Main(h.Host, nil); code != 0 {
		t.Fatalf("exit %d stderr=%q", code, h.Err.String())
	}
	if len(calls) != 2 {
		t.Fatalf("expected 2 systemd-sysupdate calls (host + k0s, not ctk), got %v", calls)
	}
	wantURL := "Path=" + dlSrv.URL + "/v26.12.4955/"
	if !strings.Contains(seenTransfer, wantURL) || !strings.Contains(seenTransfer, "Features=zfs") || !strings.Contains(seenTransfer, "Verify=yes") {
		t.Fatalf("unexpected transfer: %q", seenTransfer)
	}
	if !strings.Contains(seenFeature, "Description=ZFS") || !strings.Contains(seenDropIn, "Enabled=true") {
		t.Fatalf("missing feature/drop-in: %q %q", seenFeature, seenDropIn)
	}
	if !strings.Contains(seenK0s, wantURL) {
		t.Fatalf("unexpected k0s transfer: %q", seenK0s)
	}
	if !strings.Contains(h.Out.String(), "v26.12.4955") || !strings.Contains(h.Out.String(), "bluefinctl channel testing") {
		t.Fatalf("unexpected output: %q", h.Out.String())
	}
}

func TestGHCRErrors(t *testing.T) {
	emptyTok, manOK := mockGHCR(t, "", "26.12.4955")
	badVerTok, badVerMan := mockGHCR(t, "tok", "not valid!")
	missVerTok, missVerMan := mockGHCR(t, "tok", "")

	for _, tc := range []struct {
		name   string
		tokURL string
		manURL string
		want   string
	}{
		{"empty token", emptyTok.URL, manOK.URL, "empty GHCR token"},
		{"missing version", missVerTok.URL, missVerMan.URL, "missing org.opencontainers.image.version"},
		{"invalid version", badVerTok.URL, badVerMan.URL, "invalid testing version"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			h := hosttest.New(map[string]string{
				"BLUEFIN_GHCR_TOKEN_URL":    tc.tokURL,
				"BLUEFIN_GHCR_MANIFEST_URL": tc.manURL,
			}, nil)
			if _, err := latestTesting(h.Host); err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("got err=%v want substring %q", err, tc.want)
			}
		})
	}
}

func TestSysupdateDispatchesByChannel(t *testing.T) {
	tokSrv, manSrv := mockGHCR(t, "tok", "26.12.5000")
	dlSrv := mockDownload(t, map[string]int{
		"/v26.12.5000/SHA256SUMS": http.StatusFound,
	})
	dl404Srv := mockDownload(t, map[string]int{})
	dl503Srv := mockDownload(t, map[string]int{
		"/v26.12.5000/SHA256SUMS": http.StatusServiceUnavailable,
	})
	root := setupRoot(t)
	// Component state files exist; Sysupdate on testing must stay host-only.
	for _, p := range []string{"var/lib/k0s/k0s.raw", "var/lib/nvidia-container-toolkit/nvidia-container-toolkit.raw"} {
		full := filepath.Join(root, p)
		if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(full, nil, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	chFile := filepath.Join(root, "etc/bluefin/channel")

	t.Run("stable default", func(t *testing.T) {
		var calls [][]string
		h := hosttest.New(map[string]string{
			"BLUEFIN_ROOT":              root,
			"BLUEFIN_CHANNEL_FILE":      chFile,
			"BLUEFIN_GHCR_TOKEN_URL":    "http://127.0.0.1:0/unused",
			"BLUEFIN_GHCR_MANIFEST_URL": "http://127.0.0.1:0/unused",
		}, func(argv []string) (string, int) {
			calls = append(calls, argv)
			return "", 0
		})
		if code := Sysupdate(h.Host, nil); code != 0 {
			t.Fatalf("exit %d stderr=%q", code, h.Err.String())
		}
		if len(calls) != 1 || strings.Join(calls[0], " ") != "systemd-sysupdate update" {
			t.Fatalf("unexpected calls: %v", calls)
		}
	})

	t.Run("testing host-only", func(t *testing.T) {
		if err := os.MkdirAll(filepath.Dir(chFile), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(chFile, []byte("testing\n"), 0o644); err != nil {
			t.Fatal(err)
		}
		var calls [][]string
		var checkedTransfer, seenTransfer string
		var stagedDropIn bool
		h := hosttest.New(map[string]string{
			"BLUEFIN_ROOT":              root,
			"BLUEFIN_CHANNEL_FILE":      chFile,
			"BLUEFIN_GHCR_TOKEN_URL":    tokSrv.URL,
			"BLUEFIN_GHCR_MANIFEST_URL": manSrv.URL,
			"BLUEFIN_DOWNLOAD_BASE":     dlSrv.URL,
		}, func(argv []string) (string, int) {
			calls = append(calls, argv)
			if argv[0] == "env" {
				defs := strings.TrimPrefix(argv[2], "SYSUPDATE_LIB_DIR=")
				if b, err := os.ReadFile(filepath.Join(defs, "30-zfs.transfer")); err == nil {
					checkedTransfer = string(b)
				}
				// The helper archives the drop-in; the update must not see it.
				dropIn := filepath.Join(root, "etc/sysupdate.d/zfs.feature.d")
				if err := os.Rename(dropIn, dropIn+".disabled"); err != nil {
					t.Error(err)
				}
				return "", 1
			}
			if argv[0] == "systemd-sysupdate" && len(argv) >= 2 && strings.HasPrefix(argv[1], "--definitions=") {
				defs := strings.TrimPrefix(argv[1], "--definitions=")
				if b, err := os.ReadFile(filepath.Join(defs, "30-zfs.transfer")); err == nil {
					seenTransfer = string(b)
				}
				_, err := os.Stat(filepath.Join(defs, "zfs.feature.d"))
				stagedDropIn = err == nil
			}
			return "", 0
		})
		if code := Sysupdate(h.Host, nil); code != 0 {
			t.Fatalf("exit %d out=%q err=%q", code, h.Out.String(), h.Err.String())
		}
		if len(calls) != 2 || calls[0][0] != "env" || calls[0][1] != "SYSUPDATE_CHANNEL_RESOLVED=1" ||
			calls[0][3] != migrateProg || calls[1][0] != "systemd-sysupdate" {
			t.Fatalf("expected the feature check, then 1 host-only systemd-sysupdate call, got %v", calls)
		}
		if !strings.Contains(checkedTransfer, "Path="+dlSrv.URL+"/v26.12.5000/") {
			t.Fatalf("features must be checked against the testing release: %q", checkedTransfer)
		}
		if stagedDropIn {
			t.Fatal("a feature the check archived must not be staged for the update")
		}
		if !strings.Contains(seenTransfer, "Path="+dlSrv.URL+"/v26.12.5000/") {
			t.Fatalf("unexpected transfer: %q", seenTransfer)
		}
	})

	t.Run("testing unpublished 404 skips cleanly", func(t *testing.T) {
		if err := os.WriteFile(chFile, []byte("testing\n"), 0o644); err != nil {
			t.Fatal(err)
		}
		var calls [][]string
		h := hosttest.New(map[string]string{
			"BLUEFIN_ROOT":              root,
			"BLUEFIN_CHANNEL_FILE":      chFile,
			"BLUEFIN_GHCR_TOKEN_URL":    tokSrv.URL,
			"BLUEFIN_GHCR_MANIFEST_URL": manSrv.URL,
			"BLUEFIN_DOWNLOAD_BASE":     dl404Srv.URL,
		}, func(argv []string) (string, int) {
			calls = append(calls, argv)
			return "", 0
		})
		if code := Sysupdate(h.Host, nil); code != 0 {
			t.Fatalf("expected exit 0 on unpublished 404, got %d out=%q err=%q", code, h.Out.String(), h.Err.String())
		}
		if len(calls) != 0 {
			t.Fatalf("must not run systemd-sysupdate on 404, got %v", calls)
		}
		if !strings.Contains(h.Out.String(), "not published on GitHub Releases yet") {
			t.Fatalf("unexpected output: %q", h.Out.String())
		}
	})

	t.Run("testing SHA256SUMS error logs at err priority", func(t *testing.T) {
		if err := os.WriteFile(chFile, []byte("testing\n"), 0o644); err != nil {
			t.Fatal(err)
		}
		orig := Client.Retries
		Client.Retries = 0
		t.Cleanup(func() { Client.Retries = orig })
		h := hosttest.New(map[string]string{
			"BLUEFIN_ROOT":              root,
			"BLUEFIN_CHANNEL_FILE":      chFile,
			"BLUEFIN_GHCR_TOKEN_URL":    tokSrv.URL,
			"BLUEFIN_GHCR_MANIFEST_URL": manSrv.URL,
			"BLUEFIN_DOWNLOAD_BASE":     dl503Srv.URL,
		}, nil)
		if code := Sysupdate(h.Host, nil); code != 1 {
			t.Fatalf("expected exit 1 on 503, got %d", code)
		}
		if !strings.HasPrefix(h.Out.String(), "<3>bluefinctl sysupdate: fetch v26.12.5000 SHA256SUMS:") {
			t.Fatalf("expected <3> priority log, got %q", h.Out.String())
		}
	})

	t.Run("invalid channel logs at err priority", func(t *testing.T) {
		if err := os.WriteFile(chFile, []byte("bogus\n"), 0o644); err != nil {
			t.Fatal(err)
		}
		h := hosttest.New(map[string]string{"BLUEFIN_CHANNEL_FILE": chFile}, nil)
		if code := Sysupdate(h.Host, nil); code != 1 {
			t.Fatalf("expected exit 1, got %d", code)
		}
		if !strings.HasPrefix(h.Out.String(), "<3>bluefinctl sysupdate: invalid update channel") {
			t.Fatalf("expected <3> priority log, got %q", h.Out.String())
		}
	})

	t.Run("extra args", func(t *testing.T) {
		h := hosttest.New(nil, nil)
		if code := Sysupdate(h.Host, []string{"extra"}); code != 2 {
			t.Fatalf("expected exit 2, got %d", code)
		}
	})
}

func TestExplicitTagValidationAndDisklessGuard(t *testing.T) {
	root := setupRoot(t)
	boot := t.TempDir()
	linux := filepath.Join(boot, "EFI/Linux")
	if err := os.MkdirAll(linux, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(linux, "bluefin-server-26.12.4955.efi"), nil, 0o644); err != nil {
		t.Fatal(err)
	}
	h := hosttest.New(map[string]string{
		"BLUEFIN_ROOT":              root,
		"BLUEFIN_CHANNEL_FILE":      filepath.Join(root, "no-channel"),
		"BLUEFIN_BOOT_PATH":         boot,
		"BLUEFIN_GHCR_TOKEN_URL":    "http://127.0.0.1:0/unreachable",
		"BLUEFIN_GHCR_MANIFEST_URL": "http://127.0.0.1:0/unreachable",
	}, func(argv []string) (string, int) { return "", 0 })

	if code := Main(h.Host, []string{"v1", "v2"}); code != 2 {
		t.Errorf("extra args: exit %d", code)
	}
	if code := Main(h.Host, []string{"not-a-tag"}); code != 2 {
		t.Errorf("bad tag: exit %d", code)
	}
	if code := Main(h.Host, []string{"v26.12.4955"}); code != 0 {
		t.Errorf("explicit valid tag should skip GHCR: exit %d stderr=%q", code, h.Err.String())
	}

	if err := os.MkdirAll(filepath.Join(root, "run/machines"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "run/machines/rootdisk.raw"), nil, 0o644); err != nil {
		t.Fatal(err)
	}
	h2 := hosttest.New(map[string]string{"BLUEFIN_ROOT": root}, func(argv []string) (string, int) {
		t.Errorf("diskless must not invoke %v", argv)
		return "", 0
	})
	if code := Main(h2.Host, []string{"v26.12.4955"}); code != 1 {
		t.Errorf("diskless: exit %d", code)
	}
}

func TestPropagatesSysupdateFailure(t *testing.T) {
	root := setupRoot(t)
	h := hosttest.New(map[string]string{"BLUEFIN_ROOT": root}, func(argv []string) (string, int) {
		return "", 7
	})
	if code := Main(h.Host, []string{"v26.12.4955"}); code != 7 {
		t.Fatalf("expected exit 7, got %d", code)
	}
}

func TestFailsWhenNothingWasStaged(t *testing.T) {
	root := setupRoot(t)
	boot := t.TempDir()
	h := hosttest.New(map[string]string{
		"BLUEFIN_ROOT":      root,
		"BLUEFIN_BOOT_PATH": boot,
	}, func(argv []string) (string, int) { return "", 0 })
	if code := Main(h.Host, []string{"v26.12.4955"}); code != 1 {
		t.Fatalf("expected exit 1 when UKI not staged, got %d", code)
	}
	if !strings.Contains(h.Err.String(), "was not installed") {
		t.Fatalf("expected clear error, got %q", h.Err.String())
	}
}

func TestRespectsComponentMaskAndIgnoresBareDataDir(t *testing.T) {
	root := setupRoot(t)
	boot := t.TempDir()
	linux := filepath.Join(boot, "EFI/Linux")
	if err := os.MkdirAll(linux, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(linux, "bluefin-server-26.12.4955.efi"), nil, 0o644); err != nil {
		t.Fatal(err)
	}
	// Bare /var/lib/k0s dir without k0s.raw must not trigger k0s update.
	if err := os.MkdirAll(filepath.Join(root, "var/lib/k0s"), 0o755); err != nil {
		t.Fatal(err)
	}
	// Toolkit .raw exists, but /etc mask suppresses its transfer.
	if err := os.MkdirAll(filepath.Join(root, "var/lib/nvidia-container-toolkit"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "var/lib/nvidia-container-toolkit/nvidia-container-toolkit.raw"), nil, 0o644); err != nil {
		t.Fatal(err)
	}
	etcCtk := filepath.Join(root, "etc/sysupdate.nvidia-container-toolkit.d")
	if err := os.MkdirAll(etcCtk, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("/dev/null", filepath.Join(etcCtk, "71-ctk.transfer")); err != nil {
		t.Fatal(err)
	}
	calls := 0
	h := hosttest.New(map[string]string{
		"BLUEFIN_ROOT":         root,
		"BLUEFIN_CHANNEL_FILE": filepath.Join(root, "no-channel"),
		"BLUEFIN_BOOT_PATH":    boot,
	}, func(argv []string) (string, int) {
		if argv[0] == "systemd-sysupdate" {
			calls++
		}
		return "", 0
	})
	if code := Main(h.Host, []string{"v26.12.4955"}); code != 0 {
		t.Fatalf("exit %d stderr=%q", code, h.Err.String())
	}
	if calls != 1 {
		t.Fatalf("expected only host sysupdate call, got %d", calls)
	}
}

func TestAcceptsMainlineOnlyUKI(t *testing.T) {
	root := setupRoot(t)
	boot := t.TempDir()
	linux := filepath.Join(boot, "EFI/Linux")
	if err := os.MkdirAll(linux, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(linux, "bluefin-server_mainline-26.12.4955+3-0.efi"), nil, 0o644); err != nil {
		t.Fatal(err)
	}
	chFile := filepath.Join(root, "etc/bluefin/channel")
	if err := os.MkdirAll(filepath.Dir(chFile), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(chFile, []byte("testing\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	h := hosttest.New(map[string]string{
		"BLUEFIN_ROOT":         root,
		"BLUEFIN_CHANNEL_FILE": chFile,
		"BLUEFIN_BOOT_PATH":    boot,
	}, func(argv []string) (string, int) {
		return "", 0
	})
	if code := Main(h.Host, []string{"v26.12.4955"}); code != 0 {
		t.Fatalf("exit %d stderr=%q", code, h.Err.String())
	}
	if strings.Contains(h.Out.String(), "resumes stable") {
		t.Fatalf("testing channel should not claim it resumes stable: %q", h.Out.String())
	}
}

func TestSourceDirsAbsoluteWhenRootEmpty(t *testing.T) {
	got := sourceDirs("", "sysupdate.d")
	if len(got) != 2 || got[0] != "/usr/lib/sysupdate.d" || got[1] != "/etc/sysupdate.d" {
		t.Fatalf("sourceDirs empty root: %v", got)
	}
}

func TestMainFailsCleanlyOnUnpublished404(t *testing.T) {
	tokSrv, manSrv := mockGHCR(t, "tok", "26.12.5000")
	dl404Srv := mockDownload(t, map[string]int{})
	root := setupRoot(t)
	h := hosttest.New(map[string]string{
		"BLUEFIN_ROOT":              root,
		"BLUEFIN_CHANNEL_FILE":      filepath.Join(root, "no-channel"),
		"BLUEFIN_GHCR_TOKEN_URL":    tokSrv.URL,
		"BLUEFIN_GHCR_MANIFEST_URL": manSrv.URL,
		"BLUEFIN_DOWNLOAD_BASE":     dl404Srv.URL,
	}, func(argv []string) (string, int) {
		t.Errorf("must not invoke %v on unpublished 404", argv)
		return "", 0
	})
	if code := Main(h.Host, nil); code != 1 {
		t.Fatalf("expected exit 1, got %d", code)
	}
	if !strings.Contains(h.Err.String(), "not published on GitHub Releases yet") {
		t.Fatalf("unexpected stderr: %q", h.Err.String())
	}
}
