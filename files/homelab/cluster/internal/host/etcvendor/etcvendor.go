// Package etcvendor is bluefin-migrate-etc-vendor: keep the vendor
// drop-ins that used to live in the factory /etc in step with /usr.
//
// Images up to this change put the sshd, sysctl and journald drop-ins in
// the factory /etc, which systemd-tmpfiles copies (C) only when missing. A
// disk install keeps /etc across A/B updates, so those copies stayed at
// the version the node first booted. The drop-ins now live in /usr: sysctl
// and journald are read from /usr/lib directly, and sshd keeps a regular
// file in /etc that this helper refreshes from
// /usr/lib/bluefin/sshd_config.d on every boot.
//
// It runs every boot, on disk installs and diskless nodes alike, because
// a regular file is the only form that survives a fallback to the previous
// UKI: systemd-boot falls back automatically after three failed boots,
// the persistent /etc keeps whatever the new image left there, and the
// older /usr has no /usr/lib/bluefin. A tmpfiles L link there would
// dangle, sshd's Include glob would still match it, and sshd exits when
// it cannot open it. A real copy starts fine on either image.
//
// A copy is touched only while its content is byte-identical to a version
// an image shipped (Shipped), or already equals the current /usr copy, so
// a file an operator edited stays. Every release must add its own sshd
// drop-in's hash to Shipped: the copy this helper writes is recognised as
// vendor-owned on a later boot only by that hash.
package etcvendor

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"slices"

	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/sys"
)

// SSHDPath is the sshd drop-in's path under /etc, relative to the etc root.
const SSHDPath = "ssh/sshd_config.d/bluefin-server.conf"

// sshdUsrPath is the sshd drop-in's path under the usr root.
const sshdUsrPath = "lib/bluefin/sshd_config.d/bluefin-server.conf"

// Shipped maps each /etc path an older image copied in (or this helper
// wrote) to the sha256 of every version of it a release carried (from
// v26.09.673, the first FSDK image, on), and of the sshd drop-in as #700
// left it. Only an exact match is removed or refreshed.
var Shipped = map[string][]string{
	SSHDPath: {
		"d6db893a293261e9bc1a7ec183378f3199140039258e42ff7f231bcb0f2fc5b2",
		"cd0d2c8586c7fb9825f398990ed46ac32454b54704333485e79e31d6fd03051f",
		"b1c4085814e5b17a9ae70715a822421ebe57e485fd4b77dcb88b6e07558ef217",
		"0e04923abd1f70d8012dd95292ec7f343f17a6e6e41277517072fbe323b19989",
	},
	"sysctl.d/10-console.conf": {
		"815e73d09439ab850feafddda67cb818025d12211ebf6ab28293cacaafa7552e",
	},
	"systemd/journald.conf.d/10-console.conf": {
		"f4ef13fbdd83470bb0a462f525c6fa00d75428ecbafb4346f45bbdbeaee17db3",
	},
}

// Sync removes every unmodified copy in shipped of the sysctl/journald form
// (read from /usr now), and for the sshd drop-in leaves a regular file in
// etc with the current usr copy's content: it creates the file when
// missing, atomically rewrites it when its content is a shipped version,
// and replaces a link that resolves to the /usr copy (the tmpfiles L form
// an earlier version of this change left behind). An edited file and an
// operator's own link stay. It returns the paths it changed.
func Sync(etc, usr string, shipped map[string][]string) ([]string, error) {
	var changed []string
	for rel, sums := range shipped {
		p := filepath.Join(etc, rel)
		fi, err := os.Lstat(p)
		if errors.Is(err, fs.ErrNotExist) {
			if rel != SSHDPath {
				continue
			}
			data, err := os.ReadFile(filepath.Join(usr, sshdUsrPath))
			if err != nil {
				return changed, err
			}
			if err := writeAtomic(p, data); err != nil {
				return changed, err
			}
			changed = append(changed, rel)
			continue
		}
		if err != nil {
			return changed, err
		}
		if rel == SSHDPath {
			done, err := syncSSHD(p, fi, filepath.Join(usr, sshdUsrPath), sums)
			if err != nil {
				return changed, err
			}
			if done {
				changed = append(changed, rel)
			}
			continue
		}
		// Anything but a regular file is not a copy an image left.
		if !fi.Mode().IsRegular() {
			continue
		}
		data, err := os.ReadFile(p)
		if err != nil {
			return changed, err
		}
		sum := sha256.Sum256(data)
		if !slices.Contains(sums, hex.EncodeToString(sum[:])) {
			continue
		}
		if err := os.Remove(p); err != nil {
			return changed, err
		}
		changed = append(changed, rel)
	}
	return changed, nil
}

// syncSSHD refreshes the sshd drop-in at p from src. It reports whether p
// changed.
func syncSSHD(p string, fi fs.FileInfo, src string, sums []string) (bool, error) {
	if fi.Mode().Type() == fs.ModeSymlink {
		target, err := os.Readlink(p)
		if err != nil {
			return false, err
		}
		resolved := target
		if !filepath.IsAbs(resolved) {
			resolved = filepath.Join(filepath.Dir(p), resolved)
		}
		// Only the link tmpfiles used to make to the /usr copy becomes a
		// regular file; an operator's own link stays.
		if filepath.Clean(resolved) != filepath.Clean(src) {
			return false, nil
		}
		data, err := os.ReadFile(src)
		if err != nil {
			return false, err
		}
		return true, writeAtomic(p, data)
	}
	if !fi.Mode().IsRegular() {
		return false, nil
	}
	data, err := os.ReadFile(p)
	if err != nil {
		return false, err
	}
	current, err := os.ReadFile(src)
	if err != nil {
		return false, err
	}
	if bytes.Equal(data, current) {
		return false, nil
	}
	sum := sha256.Sum256(data)
	if !slices.Contains(sums, hex.EncodeToString(sum[:])) {
		return false, nil
	}
	return true, writeAtomic(p, current)
}

// writeAtomic replaces p with data by writing a temp file in the same
// directory and renaming it over p, so a reader never sees a partial file
// and the result is a regular file even where p was a link.
func writeAtomic(p string, data []byte) error {
	dir := filepath.Dir(p)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(dir, ".bluefin-server.conf.tmp-*")
	if err != nil {
		return err
	}
	tmpName := tmp.Name()
	defer os.Remove(tmpName)
	if err := tmp.Chmod(0o644); err != nil {
		tmp.Close()
		return err
	}
	if _, err := tmp.Write(data); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Sync(); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	if err := os.Rename(tmpName, p); err != nil {
		return err
	}
	// Make the rename itself durable; a fallback boot must find the file.
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	defer d.Close()
	return d.Sync()
}

// Main is bluefin-migrate-etc-vendor.
// Test overrides: BLUEFIN_ETC, BLUEFIN_USR.
func Main(h *sys.Host, _ []string) int {
	etc := h.Env("BLUEFIN_ETC", "/etc")
	usr := h.Env("BLUEFIN_USR", "/usr")
	changed, err := Sync(etc, usr, Shipped)
	for _, rel := range changed {
		h.Printf("bluefin-migrate-etc-vendor: refreshed %s/%s from /usr\n", etc, rel)
	}
	if err != nil {
		h.Eprintf("bluefin-migrate-etc-vendor: %v\n", err)
		return 1
	}
	return 0
}
