// Package updatetesting implements `bluefin-host update-testing [v<version>]`,
// an on-demand pull of a GitHub Pre-release (testing channel) using temporary
// systemd-sysupdate definitions. Nothing persists under /etc, so the node
// automatically resumes the stable track once a newer stable release ships.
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

	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/fetch"
	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/sys"
)

const (
	prog            = "bluefin-host update-testing"
	defaultAPIURL   = "https://api.github.com/repos/projectbluefin/server/releases?per_page=30"
	defaultDownload = "https://github.com/projectbluefin/server/releases/download"
)

var (
	tagRE  = regexp.MustCompile(`^v[0-9][0-9A-Za-z.]{0,16}$`)
	pathRE = regexp.MustCompile(`^[ \t]*Path[ \t]*=`)
)

// Client is the HTTP client used to query GitHub Releases; tests override it.
var Client = &fetch.Client{
	ConnectTimeout: 10 * time.Second,
	MaxTime:        30 * time.Second,
	MaxSize:        4 << 20,
	Retries:        2,
	Fail:           true,
}

type ghRelease struct {
	TagName    string `json:"tag_name"`
	Draft      bool   `json:"draft"`
	Prerelease bool   `json:"prerelease"`
}

type component struct {
	dir   string
	state string
}

var components = []component{
	{dir: "sysupdate.k0s.d", state: "/var/lib/k0s/k0s.raw"},
	{dir: "sysupdate.nvidia-container-toolkit.d", state: "/var/lib/nvidia-container-toolkit/nvidia-container-toolkit.raw"},
}

// Main is `bluefin-host update-testing [v<version>]`. Test overrides:
// BLUEFIN_ROOT, BLUEFIN_RELEASES_API, BLUEFIN_DOWNLOAD_BASE.
func Main(h *sys.Host, args []string) int {
	if len(args) > 1 {
		h.Eprintf("usage: %s [v<version>]\n", prog)
		return 2
	}
	root := strings.TrimSuffix(h.Getenv("BLUEFIN_ROOT"), "/")
	apiURL := h.Env("BLUEFIN_RELEASES_API", defaultAPIURL)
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
		resolved, err := latestPrerelease(h, apiURL)
		if err != nil {
			h.Eprintf("%s: %v\n", prog, err)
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
	linux := filepath.Join(h.BootPath(), "EFI", "Linux")
	uki := "bluefin-server-" + tag[1:]
	if len(sys.Glob(linux, uki+".efi")) == 0 && len(sys.Glob(linux, uki+"+*.efi")) == 0 {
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

	h.Printf("%s: updated from %s; reboot to boot it (the OS resumes stable automatically once a newer stable ships)\n", prog, tag)
	return 0
}

func latestPrerelease(h *sys.Host, apiURL string) (string, error) {
	client := *Client
	client.Sleep = h.Wait
	resp, err := client.Do(fetch.Request{
		URL: apiURL,
		Header: http.Header{
			"Accept":     []string{"application/vnd.github+json"},
			"User-Agent": []string{"bluefin-host"},
		},
	})
	if err != nil {
		return "", fmt.Errorf("fetch releases: %w", err)
	}
	var releases []ghRelease
	if err := json.Unmarshal(resp.Body, &releases); err != nil {
		return "", fmt.Errorf("parse releases: %w", err)
	}
	best := ""
	for _, r := range releases {
		if !r.Prerelease || r.Draft || !tagRE.MatchString(r.TagName) {
			continue
		}
		if best == "" || h.VersionGT(r.TagName[1:], best[1:], false) {
			best = r.TagName
		}
	}
	if best == "" {
		return "", fmt.Errorf("no testing pre-release found at %s", apiURL)
	}
	return best, nil
}

func stageDefs(root, relDir, dst, feedURL string) error {
	if err := os.MkdirAll(dst, 0o755); err != nil {
		return err
	}
	for _, src := range []string{filepath.Join(root, "usr/lib", relDir), filepath.Join(root, "etc", relDir)} {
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
