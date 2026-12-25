// Package channel manages Bluefin Server's persistent update channel setting
// (/etc/bluefin/channel). Installed nodes default to "stable" when the file is
// absent or empty; setting "testing" makes systemd-sysupdate.service track
// ghcr.io/projectbluefin/bluefin-server:testing automatically.
package channel

import (
	"fmt"
	"os"
	"strings"

	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/sys"
)

const (
	prog        = "bluefin-host channel"
	Stable      = "stable"
	Testing     = "testing"
	DefaultFile = "/etc/bluefin/channel"
)

// File returns the configured channel file path. Test overrides:
// BLUEFIN_CHANNEL_FILE, BLUEFIN_ROOT.
func File(h *sys.Host) string {
	if p := h.Getenv("BLUEFIN_CHANNEL_FILE"); p != "" {
		return p
	}
	return strings.TrimSuffix(h.Getenv("BLUEFIN_ROOT"), "/") + DefaultFile
}

// Read returns the configured channel ("stable" or "testing"). A missing or
// empty file defaults to "stable".
func Read(h *sys.Host) (string, error) {
	path := File(h)
	data, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			return Stable, nil
		}
		return "", err
	}
	v := strings.TrimSpace(string(data))
	if v == "" {
		return Stable, nil
	}
	if v != Stable && v != Testing {
		return "", fmt.Errorf("invalid update channel %q in %s (expected %q or %q)", v, path, Stable, Testing)
	}
	return v, nil
}

// Main is `bluefin-host channel [stable|testing]`. Test overrides:
// BLUEFIN_CHANNEL_FILE, BLUEFIN_ROOT, BLUEFIN_SYSTEMCTL.
func Main(h *sys.Host, args []string) int {
	if len(args) > 1 {
		h.Eprintf("usage: %s [stable|testing]\n", prog)
		return 2
	}
	if len(args) == 0 {
		ch, err := Read(h)
		if err != nil {
			h.Eprintf("%s: %v\n", prog, err)
			return 1
		}
		h.Printf("%s\n", ch)
		return 0
	}

	target := args[0]
	if target != Stable && target != Testing {
		h.Eprintf("usage: %s [stable|testing]\n", prog)
		return 2
	}

	root := strings.TrimSuffix(h.Getenv("BLUEFIN_ROOT"), "/")
	if sys.Exists(root + "/run/machines/rootdisk.raw") {
		h.Eprintf("%s: diskless nodes have no A/B slots; point the boot server at :testing or :stable instead\n", prog)
		return 1
	}

	file := File(h)
	if target == Testing {
		dir := sys.Dir(file)
		if dir != "" && dir != file {
			if err := os.MkdirAll(dir, 0o755); err != nil {
				h.Eprintf("%s: %v\n", prog, err)
				return 1
			}
		}
		tmp := file + ".tmp"
		if err := os.WriteFile(tmp, []byte(Testing+"\n"), 0o644); err != nil {
			h.Eprintf("%s: %v\n", prog, err)
			return 1
		}
		if err := os.Chmod(tmp, 0o644); err != nil {
			_ = os.Remove(tmp)
			h.Eprintf("%s: %v\n", prog, err)
			return 1
		}
		if err := os.Rename(tmp, file); err != nil {
			_ = os.Remove(tmp)
			h.Eprintf("%s: %v\n", prog, err)
			return 1
		}
		h.Printf("%s: switched to testing (run 'systemctl start systemd-sysupdate.service' or wait for systemd-sysupdate.timer)\n", prog)
	} else {
		if err := os.Remove(file); err != nil && !os.IsNotExist(err) {
			h.Eprintf("%s: %v\n", prog, err)
			return 1
		}
		h.Printf("%s: switched to stable\n", prog)
	}

	systemctl := h.Env("BLUEFIN_SYSTEMCTL", "systemctl")
	if h.Test(true, systemctl, "is-enabled", "--quiet", "bluefin-update-status.service") {
		h.Test(true, systemctl, "start", "--no-block", "bluefin-update-status.service")
	}
	return 0
}
