// Package diskless holds the systemd-sysupdated.service drop-in's mask of the
// UKI transfers on diskless boots.
package diskless

import (
	"strings"

	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/sys"
)

// MaskUKITransfer is systemd-sysupdated.service's ExecStartPre= on diskless
// boots: no ESP is mounted, so 20-uki.transfer and 21-uki-mainline.transfer
// (PathRelativeTo=boot) cannot resolve $BOOT and systemd-sysupdate would
// refuse every verb for the host (#375). Diskless nodes never update their
// UKI, so mask both transfers for this boot. --root=DIR is for tests.
func MaskUKITransfer(h *sys.Host, args []string) int {
	root := ""
	for _, arg := range args {
		r, ok := strings.CutPrefix(arg, "--root=")
		if !ok {
			h.Eprintf("bluefin-host mask-uki-transfer: unknown argument: %s\n", arg)
			return 2
		}
		root = strings.TrimSuffix(r, "/")
	}
	if !sys.Exists(root + "/run/machines/rootdisk.raw") {
		return 0
	}
	dir := root + "/run/sysupdate.d"
	if err := sys.MkdirP(dir); err != nil {
		h.Eprintf("bluefin-host mask-uki-transfer: %v\n", err)
		return 1
	}
	for _, transfer := range []string{"20-uki.transfer", "21-uki-mainline.transfer"} {
		if err := sys.SymlinkForce("/dev/null", dir+"/"+transfer); err != nil {
			h.Eprintf("bluefin-host mask-uki-transfer: %v\n", err)
			return 1
		}
	}
	return 0
}
