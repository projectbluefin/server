package diskless

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/hosttest"
)

func TestMaskUKITransfer(t *testing.T) {
	for _, diskless := range []bool{true, false} {
		root := t.TempDir()
		if diskless {
			if err := os.MkdirAll(filepath.Join(root, "run", "machines"), 0o755); err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(filepath.Join(root, "run", "machines", "rootdisk.raw"), nil, 0o644); err != nil {
				t.Fatal(err)
			}
		}
		for i := 0; i < 2; i++ {
			h := hosttest.New(nil, nil)
			if code := MaskUKITransfer(h.Host, []string{"--root=" + root + "/"}); code != 0 {
				t.Fatalf("exit %d: %s", code, h.Err)
			}
		}
		for _, transfer := range []string{"20-uki.transfer", "21-uki-mainline.transfer"} {
			target, err := os.Readlink(filepath.Join(root, "run", "sysupdate.d", transfer))
			if diskless != (err == nil && target == "/dev/null") {
				t.Errorf("diskless=%v %s: %q %v", diskless, transfer, target, err)
			}
		}
	}
	if code := MaskUKITransfer(hosttest.New(nil, nil).Host, []string{"--bogus"}); code != 2 {
		t.Errorf("unknown argument: %d", code)
	}
}
