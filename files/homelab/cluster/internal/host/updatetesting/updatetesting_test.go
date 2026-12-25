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

func TestResolvesNewestPrereleaseAndPreservesFeatures(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode([]ghRelease{
			{TagName: "v26.12.9999", Draft: true, Prerelease: true},
			{TagName: "v26.12.5000", Draft: false, Prerelease: false},
			{TagName: "bad-tag", Draft: false, Prerelease: true},
			{TagName: "v26.12.4900", Draft: false, Prerelease: true},
			{TagName: "v26.12.4955", Draft: false, Prerelease: true},
		})
	}))
	defer srv.Close()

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
		"BLUEFIN_ROOT":          root,
		"BLUEFIN_BOOT_PATH":     boot,
		"BLUEFIN_RELEASES_API":  srv.URL,
		"BLUEFIN_DOWNLOAD_BASE": "https://dl.example/releases/download",
	}, func(argv []string) (string, int) {
		if argv[0] == "systemd-analyze" && len(argv) == 5 && argv[1] == "compare-versions" {
			if argv[2] > argv[4] {
				return "", 0
			}
			return "", 1
		}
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
	wantURL := "Path=https://dl.example/releases/download/v26.12.4955/"
	if !strings.Contains(seenTransfer, wantURL) || !strings.Contains(seenTransfer, "Features=zfs") || !strings.Contains(seenTransfer, "Verify=yes") {
		t.Fatalf("unexpected transfer: %q", seenTransfer)
	}
	if !strings.Contains(seenFeature, "Description=ZFS") || !strings.Contains(seenDropIn, "Enabled=true") {
		t.Fatalf("missing feature/drop-in: %q %q", seenFeature, seenDropIn)
	}
	if !strings.Contains(seenK0s, wantURL) {
		t.Fatalf("unexpected k0s transfer: %q", seenK0s)
	}
	if !strings.Contains(h.Out.String(), "v26.12.4955") {
		t.Fatalf("expected tag in output, got %q", h.Out.String())
	}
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
		"BLUEFIN_ROOT":         root,
		"BLUEFIN_BOOT_PATH":    boot,
		"BLUEFIN_RELEASES_API": "http://127.0.0.1:0/unreachable",
	}, func(argv []string) (string, int) { return "", 0 })

	if code := Main(h.Host, []string{"v1", "v2"}); code != 2 {
		t.Errorf("extra args: exit %d", code)
	}
	if code := Main(h.Host, []string{"not-a-tag"}); code != 2 {
		t.Errorf("bad tag: exit %d", code)
	}
	if code := Main(h.Host, []string{"v26.12.4955"}); code != 0 {
		t.Errorf("explicit valid tag should skip API: exit %d stderr=%q", code, h.Err.String())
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
		"BLUEFIN_ROOT":      root,
		"BLUEFIN_BOOT_PATH": boot,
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
	h := hosttest.New(map[string]string{
		"BLUEFIN_ROOT":      root,
		"BLUEFIN_BOOT_PATH": boot,
	}, func(argv []string) (string, int) {
		return "", 0
	})
	if code := Main(h.Host, []string{"v26.12.4955"}); code != 0 {
		t.Fatalf("exit %d stderr=%q", code, h.Err.String())
	}
}
