// Package updatetesting implements `bluefinctl update-testing [v<version>]`
// and `bluefinctl sysupdate`.
//
// The latest testing version is resolved from the GHCR `:testing` OCI manifest
// annotation (`org.opencontainers.image.version`) rather than api.github.com so
// nodes never hit GitHub's unauthenticated 60 req/hr API rate limit. Payloads
// are still downloaded from GitHub Releases and GPG-verified against the image
// keyring via systemd-sysupdate.
package updatetesting

import (
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"

	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/channel"
	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/fetch"
	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/sys"
)

const (
	prog                   = "bluefinctl update-testing"
	sysupdateProg          = "bluefinctl sysupdate"
	migrateProg            = "/usr/bin/bluefin-sysupdate-migrate"
	defaultGHCRTokenURL    = "https://ghcr.io/token?scope=repository:projectbluefin/bluefin-server:pull"
	defaultGHCRManifestURL = "https://ghcr.io/v2/projectbluefin/bluefin-server/manifests/testing"
	defaultDownload        = "https://github.com/projectbluefin/server/releases/download"
	ociVersionAnnotation   = "org.opencontainers.image.version"
)

var (
	tagRE  = regexp.MustCompile(`^v[0-9][0-9A-Za-z.]{0,16}$`)
	pathRE = regexp.MustCompile(`^[ \t]*Path[ \t]*=`)
)

// Client is the HTTP client used to query GHCR; tests override it.
var Client = &fetch.Client{
	ConnectTimeout: 10 * time.Second,
	MaxTime:        30 * time.Second,
	MaxSize:        4 << 20,
	Retries:        2,
	Fail:           true,
}

type ghcrToken struct {
	Token string `json:"token"`
}

type ociManifest struct {
	Annotations map[string]string `json:"annotations"`
}

type component struct {
	dir   string
	state string
}

var components = []component{
	{dir: "sysupdate.k0s.d", state: "/var/lib/k0s/k0s.raw"},
	{dir: "sysupdate.nvidia-container-toolkit.d", state: "/var/lib/nvidia-container-toolkit/nvidia-container-toolkit.raw"},
}

// Sysupdate is `bluefinctl sysupdate`, invoked by systemd-sysupdate.service.
// On stable (the default) it runs plain `systemd-sysupdate update`. On testing
// it resolves the latest testing tag from GHCR and runs a host-only update;
// independent components (k0s, nvidia-container-toolkit) stay manual.
// Test overrides: BLUEFIN_CHANNEL_FILE, BLUEFIN_ROOT, BLUEFIN_GHCR_TOKEN_URL,
// BLUEFIN_GHCR_MANIFEST_URL, BLUEFIN_DOWNLOAD_BASE.
func Sysupdate(h *sys.Host, args []string) int {
	if len(args) > 0 {
		h.Eprintf("usage: %s\n", sysupdateProg)
		return 2
	}
	ch, err := channel.Read(h)
	if err != nil {
		h.Log(sys.Err, fmt.Sprintf("%s: %v", sysupdateProg, err))
		return 1
	}
	if ch == channel.Stable {
		return h.Exec("systemd-sysupdate", "update")
	}

	root := strings.TrimSuffix(h.Getenv("BLUEFIN_ROOT"), "/")
	downloadBase := strings.TrimRight(h.Env("BLUEFIN_DOWNLOAD_BASE", defaultDownload), "/")
	tag, err := latestTesting(h)
	if err != nil {
		h.Log(sys.Err, fmt.Sprintf("%s: %v", sysupdateProg, err))
		return 1
	}
	ok, err := releaseExists(h, downloadBase, tag)
	if err != nil {
		h.Log(sys.Err, fmt.Sprintf("%s: fetch %s SHA256SUMS: %v", sysupdateProg, tag, err))
		return 1
	}
	if !ok {
		h.Printf("%s: %s is not published on GitHub Releases yet; trying again at the next check\n", sysupdateProg, tag)
		return 0
	}

	tmp, err := os.MkdirTemp("", "bluefin-sysupdate-testing.")
	if err != nil {
		h.Log(sys.Err, fmt.Sprintf("%s: %v", sysupdateProg, err))
		return 1
	}
	defer os.RemoveAll(tmp)

	feedURL := downloadBase + "/" + tag + "/"
	checkDefs := filepath.Join(tmp, "check.d")
	if err := stageDefs(root, "sysupdate.d", checkDefs, feedURL); err != nil {
		h.Log(sys.Err, fmt.Sprintf("%s: %v", sysupdateProg, err))
		return 1
	}
	// Archive or restore enabled features by what this release ships. The
	// helper's own ExecStartPre= run leaves the testing channel to us, because
	// the shipped transfers point at stable. As there, a failure does not
	// block the update.
	h.Exec("env", "SYSUPDATE_CHANNEL_RESOLVED=1", "SYSUPDATE_LIB_DIR="+checkDefs, migrateProg)

	// Staged after the check, so it sees the drop-ins the check left enabled.
	hostDefs := filepath.Join(tmp, "sysupdate.d")
	if err := stageDefs(root, "sysupdate.d", hostDefs, feedURL); err != nil {
		h.Log(sys.Err, fmt.Sprintf("%s: %v", sysupdateProg, err))
		return 1
	}
	return h.Exec("systemd-sysupdate", "--definitions="+hostDefs, "update")
}

// Main is `bluefinctl update-testing [v<version>]`. Test overrides:
// BLUEFIN_CHANNEL_FILE, BLUEFIN_ROOT, BLUEFIN_GHCR_TOKEN_URL,
// BLUEFIN_GHCR_MANIFEST_URL, BLUEFIN_DOWNLOAD_BASE.
func Main(h *sys.Host, args []string) int {
	if len(args) > 1 {
		h.Eprintf("usage: %s [v<version>]\n", prog)
		return 2
	}
	root := strings.TrimSuffix(h.Getenv("BLUEFIN_ROOT"), "/")
	downloadBase := strings.TrimRight(h.Env("BLUEFIN_DOWNLOAD_BASE", defaultDownload), "/")

	var tag string
	if len(args) == 1 {
		if !tagRE.MatchString(args[0]) {
			h.Eprintf("%s: invalid release tag %q\n", prog, args[0])
			return 2
		}
		tag = args[0]
	}

	if sys.Exists(root + "/run/machines/rootdisk.raw") {
		h.Eprintf("%s: diskless nodes have no A/B slots; reboot into a testing image instead\n", prog)
		return 1
	}

	if tag == "" {
		resolved, err := latestTesting(h)
		if err != nil {
			h.Eprintf("%s: %v\n", prog, err)
			return 1
		}
		ok, err := releaseExists(h, downloadBase, resolved)
		if err != nil {
			h.Eprintf("%s: fetch %s SHA256SUMS: %v\n", prog, resolved, err)
			return 1
		}
		if !ok {
			h.Eprintf("%s: %s is not published on GitHub Releases yet; try again in a few minutes or pass an earlier v<ver>\n", prog, resolved)
			return 1
		}
		tag = resolved
	}

	tmp, err := os.MkdirTemp("", "bluefin-update-testing.")
	if err != nil {
		h.Eprintf("%s: %v\n", prog, err)
		return 1
	}
	defer os.RemoveAll(tmp)

	feedURL := downloadBase + "/" + tag + "/"
	hostDefs := filepath.Join(tmp, "sysupdate.d")
	if err := stageDefs(root, "sysupdate.d", hostDefs, feedURL); err != nil {
		h.Eprintf("%s: %v\n", prog, err)
		return 1
	}
	if rc := h.Exec("systemd-sysupdate", "--definitions="+hostDefs, "update"); rc != 0 {
		return rc
	}
	// `systemd-sysupdate update` also exits 0 when it staged nothing (e.g. an older tag).
	if !sys.HasUKI(h.BootPath(), tag[1:]) {
		h.Eprintf("%s: %s was not installed; is it older than the installed version?\n", prog, tag)
		return 1
	}

	for _, c := range components {
		if !sys.Exists(root + c.state) {
			continue
		}
		compDefs := filepath.Join(tmp, c.dir)
		if err := stageDefs(root, c.dir, compDefs, feedURL); err != nil {
			h.Eprintf("%s: %v\n", prog, err)
			return 1
		}
		if len(sys.Glob(compDefs, "*.transfer")) == 0 {
			continue
		}
		h.Printf("%s: also updating %s from %s; the timer does not update it, and k0s controllers must be updated before workers\n", prog, c.state, tag)
		if rc := h.Exec("systemd-sysupdate", "--definitions="+compDefs, "update"); rc != 0 {
			return rc
		}
	}

	if ch, err := channel.Read(h); err == nil && ch == channel.Testing {
		h.Printf("%s: updated from %s; reboot to boot it\n", prog, tag)
	} else {
		h.Printf("%s: updated from %s; reboot to boot it (the OS resumes stable automatically once a newer stable ships; use 'bluefinctl channel testing' to stay on testing)\n", prog, tag)
	}
	return 0
}

func latestTesting(h *sys.Host) (string, error) {
	tokenURL := h.Env("BLUEFIN_GHCR_TOKEN_URL", defaultGHCRTokenURL)
	manifestURL := h.Env("BLUEFIN_GHCR_MANIFEST_URL", defaultGHCRManifestURL)

	client := *Client
	client.Sleep = h.Wait
	tokResp, err := client.Do(fetch.Request{
		URL: tokenURL,
		Header: http.Header{
			"User-Agent": []string{"bluefinctl"},
		},
	})
	if err != nil {
		return "", fmt.Errorf("fetch GHCR token: %w", err)
	}
	var tok ghcrToken
	if err := json.Unmarshal(tokResp.Body, &tok); err != nil {
		return "", fmt.Errorf("parse GHCR token: %w", err)
	}
	if tok.Token == "" {
		return "", fmt.Errorf("empty GHCR token from %s", tokenURL)
	}

	manResp, err := client.Do(fetch.Request{
		URL: manifestURL,
		Header: http.Header{
			"Authorization": []string{"Bearer " + tok.Token},
			"Accept":        []string{"application/vnd.oci.image.manifest.v1+json"},
			"User-Agent":    []string{"bluefinctl"},
		},
	})
	if err != nil {
		return "", fmt.Errorf("fetch GHCR testing manifest: %w", err)
	}
	var man ociManifest
	if err := json.Unmarshal(manResp.Body, &man); err != nil {
		return "", fmt.Errorf("parse GHCR testing manifest: %w", err)
	}
	ver := man.Annotations[ociVersionAnnotation]
	if ver == "" {
		return "", fmt.Errorf("missing %s annotation in %s", ociVersionAnnotation, manifestURL)
	}
	tag := "v" + ver
	if !tagRE.MatchString(tag) {
		return "", fmt.Errorf("invalid testing version %q from %s", ver, manifestURL)
	}
	return tag, nil
}

// releaseExists reports whether tag's SHA256SUMS is published at downloadBase.
// GHCR :testing is pushed before the GitHub Release is created; Client does not
// follow redirects, so an existing asset answers 302 (or 200 on a mirror) and
// a missing one answers 404.
func releaseExists(h *sys.Host, downloadBase, tag string) (bool, error) {
	client := *Client
	client.Sleep = h.Wait
	resp, err := client.Do(fetch.Request{
		URL: downloadBase + "/" + tag + "/SHA256SUMS",
		Header: http.Header{
			"User-Agent": []string{"bluefinctl"},
		},
	})
	if err != nil {
		if resp != nil && resp.Code == http.StatusNotFound {
			return false, nil
		}
		return false, err
	}
	return true, nil
}

func stageDefs(root, relDir, dst, feedURL string) error {
	if err := os.MkdirAll(dst, 0o755); err != nil {
		return err
	}
	for _, src := range sourceDirs(root, relDir) {
		entries, err := os.ReadDir(src)
		if err != nil {
			if os.IsNotExist(err) {
				continue
			}
			return err
		}
		for _, entry := range entries {
			name := entry.Name()
			full := filepath.Join(src, name)
			if isMasked(full) {
				if strings.HasSuffix(name, ".transfer") {
					_ = os.Remove(filepath.Join(dst, name))
				}
				continue
			}
			switch {
			case strings.HasSuffix(name, ".transfer"):
				data, err := os.ReadFile(full)
				if err != nil {
					return err
				}
				if err := os.WriteFile(filepath.Join(dst, name), rewritePath(data, feedURL), 0o644); err != nil {
					return err
				}
			case strings.HasSuffix(name, ".feature"):
				data, err := os.ReadFile(full)
				if err != nil {
					return err
				}
				if err := os.WriteFile(filepath.Join(dst, name), data, 0o644); err != nil {
					return err
				}
			case strings.HasSuffix(name, ".feature.d") && entry.IsDir():
				if err := copyDropIns(full, filepath.Join(dst, name)); err != nil {
					return err
				}
			}
		}
	}
	return nil
}

func sourceDirs(root, relDir string) []string {
	if root == "" {
		root = "/"
	}
	return []string{filepath.Join(root, "usr/lib", relDir), filepath.Join(root, "etc", relDir)}
}

func copyDropIns(src, dst string) error {
	entries, err := os.ReadDir(src)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(dst, 0o755); err != nil {
		return err
	}
	for _, entry := range entries {
		if entry.IsDir() || !strings.HasSuffix(entry.Name(), ".conf") {
			continue
		}
		data, err := os.ReadFile(filepath.Join(src, entry.Name()))
		if err != nil {
			return err
		}
		if err := os.WriteFile(filepath.Join(dst, entry.Name()), data, 0o644); err != nil {
			return err
		}
	}
	return nil
}

func isMasked(path string) bool {
	target, err := os.Readlink(path)
	return err == nil && target == "/dev/null"
}

// rewritePath replaces Path= inside [Source] while leaving Features=, Verify=,
// and every other line untouched.
func rewritePath(data []byte, feedURL string) []byte {
	terminated := len(data) > 0 && data[len(data)-1] == '\n'
	lines := sys.Lines(data, true)
	inSource := false
	var b strings.Builder
	for i, line := range lines {
		trimmed := strings.TrimSpace(line)
		if strings.HasPrefix(trimmed, "[") && strings.HasSuffix(trimmed, "]") {
			inSource = trimmed == "[Source]"
		} else if inSource && pathRE.MatchString(line) {
			line = "Path=" + feedURL
		}
		b.WriteString(line)
		if i < len(lines)-1 || terminated {
			b.WriteByte('\n')
		}
	}
	return []byte(b.String())
}
