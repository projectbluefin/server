// Package unused is bluefin-disable-unused-migrate: on a node that first
// booted an image without 80-bluefin-unused.preset, apply its lines once.
//
// Presets apply on first boot only, so isnsd and systemd-homed, which FSDK's
// implicit "enable" turned on there, stay enabled across A/B updates. This
// runs `systemctl preset --now` on exactly those units: the shipped preset
// disables and stops them, and a node whose own preset (e.g. Ignition's
// 20-ignition.preset) enables one keeps it. It runs once; a stamp in /var
// suppresses later boots.
package unused

import "github.com/projectbluefin/server/files/homelab/cluster/internal/host/sys"

const Stamp = "/var/lib/bluefin/disable-unused-migrate.stamp"

// Units are the units 80-bluefin-unused.preset disables.
var Units = []string{
	"isnsd.socket",
	"isnsd.service",
	"systemd-homed-activate.service",
	"systemd-homed.service",
}

// Migrate is bluefin-disable-unused-migrate.
// Test overrides: BLUEFIN_SYSTEMCTL, BLUEFIN_DISABLE_UNUSED_STAMP.
func Migrate(h *sys.Host, _ []string) int {
	systemctl := h.Env("BLUEFIN_SYSTEMCTL", "systemctl")
	stamp := h.Env("BLUEFIN_DISABLE_UNUSED_STAMP", Stamp)
	failed := false
	for _, unit := range Units {
		// If the unit file is not installed on this image version, nothing to disable.
		// Decide from stdout, not the exit status: whether a missing unit
		// makes list-unit-files exit non-zero varies by systemd version, and
		// an exit-0 call with no output must not fall through to preset,
		// which would fail and retry on every boot. A unit line means the
		// unit is installed; no output means it is not, whatever the code.
		out, code := h.Output(true, systemctl, "list-unit-files", "--no-legend", unit)
		if sys.TrimSpace(out) == "" {
			if code != 0 {
				h.Eprintf("bluefin-disable-unused-migrate: systemctl list-unit-files --no-legend %s exited %d with no output; treating %s as not installed\n", unit, code, unit)
			} else {
				h.Eprintf("bluefin-disable-unused-migrate: systemctl list-unit-files --no-legend %s returned no output; treating %s as not installed\n", unit, unit)
			}
			continue
		}
		if h.Exec(systemctl, "preset", "--now", unit) != 0 {
			h.Eprintf("bluefin-disable-unused-migrate: systemctl preset --now %s failed\n", unit)
			failed = true
		}
	}
	if failed {
		// No stamp: try again next boot. Exit 0 despite the failure: this
		// runs on the first (boot-counted) boot into the new image, and a
		// failed unit fails systemd-boot-check-no-failures, so the update
		// is never blessed and systemd-boot rolls it back. The per-unit
		// failures above are already logged; the missing stamp is the retry.
		return 0
	}
	if err := sys.MkdirP(sys.Dir(stamp)); err != nil {
		h.Eprintf("bluefin-disable-unused-migrate: %v\n", err)
		// Exit 0 for the same boot-gate reason as above; no stamp, so the
		// next boot retries.
		return 0
	}
	if err := sys.Truncate(stamp); err != nil {
		h.Eprintf("bluefin-disable-unused-migrate: %v\n", err)
		return 0
	}
	h.Printf("bluefin-disable-unused-migrate: applied the preset to %d unit(s)\n", len(Units))
	return 0
}
