// Package sysupdatemigrate is bluefin-sysupdate-migrate: prune
// systemd-sysupdate features the current release no longer ships, so a
// retired feature cannot silently stop updates (#688).
//
// systemd-sysupdate only applies an update set when every feature enabled
// under /etc/sysupdate.d/<feature>.feature.d/ is also provided by the
// release. When a feature leaves the release manifest -- for example
// Homebrew becoming a first-boot seed instead of an opt-in extension -- the
// matching /etc drop-in can no longer be satisfied, and systemd-sysupdate
// quietly reports "No update needed" instead of updating.
//
// The node that stalls still ships the retired feature's transfers locally;
// only the remote release dropped them. So a feature is retired when none
// of the local transfers that list it find a file matching their [Source]
// MatchPattern in the remote SHA256SUMS at the newest version. A feature
// with no local transfer at all is also retired. If a manifest cannot be
// fetched or verified, the feature is left alone: an offline node must
// never lose a working feature.
//
// Coverage: this runs at boot (bluefin-sysupdate-migrate.service) and as an
// ExecStartPre of systemd-sysupdate.service, so it covers timer-triggered
// updates and `systemctl start systemd-sysupdate.service`. A direct
// `systemd-sysupdate update` or `updatectl update` (through
// systemd-sysupdated) does not run either path and is not covered.
//
// Trade-off: a release that is missing a feature's files by mistake is
// treated like one that retired the feature on purpose: the drop-in is
// archived and the node updates without that feature until a later release
// ships it again, when the restore loop below re-enables it. Release
// uploads are all-or-nothing, so this should not happen in practice.
//
// This helper runs ahead of the update path, archives each retired /etc
// drop-in as <feature>.feature.d.disabled, and restores it if a later
// release ships the feature again.
package sysupdatemigrate

import (
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/sys"
)

// featureState is per feature: "yes" once a remote manifest lists a match
// for one of its transfers, "unknown" when a manifest could not be read or
// verified, else "no" (or absent when no transfer lists the feature).
const (
	stateYes     = "yes"
	stateNo      = "no"
	stateUnknown = "unknown"
)

var manifestLine = regexp.MustCompile(`(?m)^[0-9a-f]{64}([[:space:]]|\*)`)

// HTTPClient fetches the remote manifests. Unlike fetch.Client it follows
// redirects: the shipped transfers point at GitHub's
// releases/latest/download/, which redirects to a signed URL, and the bash
// helper's `curl -L` followed it. Tests replace it.
var HTTPClient = &http.Client{}

func info(h *sys.Host, format string, a ...any) {
	h.Printf("bluefin-sysupdate-migrate: %s\n", fmt.Sprintf(format, a...))
}

func warn(h *sys.Host, format string, a ...any) {
	h.Eprintf("bluefin-sysupdate-migrate: warning: %s\n", fmt.Sprintf(format, a...))
}

// keyring is the import pubring systemd verifies SHA256SUMS.gpg against:
// BLUEFIN_IMPORT_KEYRING, else /etc/systemd/import-pubring.pgp when it
// exists (the operator override), else the vendor keyring. Same rule as
// diskless.Check.
func keyring(h *sys.Host) string {
	if k := h.Getenv("BLUEFIN_IMPORT_KEYRING"); k != "" {
		return k
	}
	k := "/usr/lib/systemd/import-pubring.pgp"
	if sys.Exists("/etc/systemd/import-pubring.pgp") {
		k = "/etc/systemd/import-pubring.pgp"
	}
	return k
}

// fetchBytes returns the body at rawurl: a local file for file:// URLs
// (what the tests use, and what curl accepted), otherwise an HTTP GET that
// follows redirects and requires a 200.
func fetchBytes(client *http.Client, rawurl string) ([]byte, error) {
	if strings.HasPrefix(rawurl, "file://") {
		p := strings.TrimPrefix(rawurl, "file://")
		p = strings.TrimPrefix(p, "localhost")
		return os.ReadFile(p)
	}
	resp, err := client.Get(rawurl)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("%s: %s", rawurl, resp.Status)
	}
	return io.ReadAll(io.LimitReader(resp.Body, 1<<24))
}

// verifyManifest reports whether the detached signature sig verifies sums
// against keyring with gpgv, the same check diskless.Check runs and the
// one systemd-sysupdate itself applies (Verify=yes). A manifest that does
// not verify is treated like an unreachable one, so a TLS-intercepting
// proxy can at worst stop pruning, never archive a working feature.
func verifyManifest(h *sys.Host, sums, sig, ring, gnupg string) bool {
	_, code := h.Runner.Run(sys.Cmd{
		Argv: []string{"gpgv", "--keyring", ring, sig, sums},
		Env:  []string{"GNUPGHOME=" + gnupg},
	})
	return code == 0
}

// fetcher caches each verified manifest body by its SHA256SUMS URL.
type fetcher struct {
	client *http.Client
	ring   string
	tmp    string
	gnupg  string
	count  int
	cache  map[string]string
}

const fetchFailed = "__FETCH_FAILED__"

// manifest returns the verified SHA256SUMS body for base (a transfer's
// [Source] Path), fetching each URL once. ok is false when the manifest
// cannot be read, is not a SHA256SUMS, or does not verify.
func (f *fetcher) manifest(h *sys.Host, base string) (body string, ok bool) {
	url := strings.TrimSuffix(base, "/") + "/SHA256SUMS"
	if cached, seen := f.cache[url]; seen {
		if cached == fetchFailed {
			return "", false
		}
		return cached, true
	}
	f.count++
	bodyBytes, err := fetchBytes(f.client, url)
	body = string(bodyBytes)
	switch {
	case err != nil:
	case !manifestLine.MatchString(body):
		// curl -f only fails on HTTP >= 400, so a captive portal or proxy
		// error page can come back 200 with an HTML body and be trusted as
		// a manifest. Only trust a real SHA256SUMS: at least one "<64 hex>
		// <filename>" line. Anything else is treated as unreachable, so a
		// non-release response never archives a working feature. (The
		// signature check below is the real boundary; this keeps a
		// well-signed non-manifest from being parsed as one.)
		err = fmt.Errorf("not a SHA256SUMS manifest")
	default:
		sumsPath := filepath.Join(f.tmp, fmt.Sprintf("sums%d", f.count))
		sigPath := sumsPath + ".gpg"
		sig, serr := fetchBytes(f.client, strings.TrimSuffix(base, "/")+"/SHA256SUMS.gpg")
		if serr == nil {
			serr = os.WriteFile(sumsPath, bodyBytes, 0o666)
		}
		if serr == nil {
			serr = os.WriteFile(sigPath, sig, 0o666)
		}
		if serr != nil {
			err = serr
		} else if !verifyManifest(h, sumsPath, sigPath, f.ring, f.gnupg) {
			err = fmt.Errorf("SHA256SUMS from %s/ does not verify against %s", strings.TrimSuffix(base, "/"), f.ring)
		}
	}
	if err != nil {
		warn(h, "%v; leaving features that need it alone", err)
		f.cache[url] = fetchFailed
		return "", false
	}
	f.cache[url] = body
	return body, true
}

// patternRegex turns a MatchPattern into an anchored regex; @v is the
// version wildcard ([^[:space:]]+).
func patternRegex(pat string) *regexp.Regexp {
	parts := strings.Split(pat, "@v")
	for i, p := range parts {
		parts[i] = regexp.QuoteMeta(p)
	}
	return regexp.MustCompile("^" + strings.Join(parts, `[^[:space:]]+`) + "$")
}

type transfer struct {
	features string
	path     string
	pattern  string
}

// parseTransfer reads one .transfer file's [Transfer] Features and
// [Source] Path/MatchPattern, trimming values and taking MatchPattern's
// first word, like the bash helper.
func parseTransfer(file string) (transfer, error) {
	var t transfer
	data, err := os.ReadFile(file)
	if err != nil {
		return t, err
	}
	section := ""
	for _, raw := range sys.Lines(data, false) {
		line := sys.TrimSpace(raw)
		switch {
		case len(line) >= 2 && strings.HasPrefix(line, "[") && strings.HasSuffix(line, "]"):
			section = line
		case line == "" || strings.HasPrefix(line, "#") || strings.HasPrefix(line, ";"):
			continue
		}
		key, value := line, line
		if i := strings.Index(line, "="); i >= 0 {
			key, value = sys.TrimSpace(line[:i]), sys.TrimSpace(line[i+1:])
		}
		switch section + ":" + key {
		case "[Transfer]:Features":
			t.features += " " + strings.ReplaceAll(value, ",", " ")
		case "[Source]:Path":
			t.path = value
		case "[Source]:MatchPattern":
			if fields := strings.Fields(value); len(fields) > 0 {
				t.pattern = fields[0]
			} else {
				t.pattern = ""
			}
		}
	}
	return t, nil
}

// collectFeatureState records, for every transfer, whether the remote
// release still ships the files its features need. A transfer in a
// higher-precedence directory masks the same name below.
func collectFeatureState(h *sys.Host, f *fetcher, dirs []string) (state map[string]string, seen map[string]bool, err error) {
	state = map[string]string{}
	seen = map[string]bool{}
	seenTransfer := map[string]bool{}
	for _, dir := range dirs {
		if dir == "" {
			continue
		}
		for _, file := range sys.Glob(dir, "*.transfer") {
			base := filepath.Base(file)
			if seenTransfer[base] {
				continue
			}
			seenTransfer[base] = true
			t, perr := parseTransfer(file)
			if perr != nil {
				return nil, nil, perr
			}
			if sys.TrimSpace(t.features) == "" {
				continue
			}
			found := stateUnknown
			if t.path != "" && t.pattern != "" {
				if body, ok := f.manifest(h, t.path); ok {
					found = stateNo
					rx := patternRegex(t.pattern)
					for _, line := range strings.Split(body, "\n") {
						name := line
						if fields := strings.Fields(line); len(fields) > 0 {
							name = fields[len(fields)-1]
						}
						name = strings.TrimPrefix(name, "*")
						if rx.MatchString(name) {
							found = stateYes
							break
						}
					}
				}
			}
			for _, feature := range strings.Fields(t.features) {
				seen[feature] = true
				switch {
				case found == stateYes:
					state[feature] = stateYes
				case found == stateUnknown && state[feature] != stateYes:
					state[feature] = stateUnknown
				case found == stateNo && state[feature] != stateYes && state[feature] != stateUnknown:
					state[feature] = stateNo
				}
			}
		}
	}
	return state, seen, nil
}

// Main is bluefin-sysupdate-migrate. Paths are overridable through the
// environment so tests can exercise the logic against a scratch tree:
// SYSUPDATE_ETC_DIR, SYSUPDATE_LIB_DIR (colon-separated, highest
// precedence first), SYSUPDATE_ARCHIVE_SUFFIX and SYSUPDATE_FETCH_TIMEOUT
// (seconds).
func Main(h *sys.Host, _ []string) int {
	etcDir := h.Env("SYSUPDATE_ETC_DIR", "/etc/sysupdate.d")
	libDirs := strings.Split(h.Env("SYSUPDATE_LIB_DIR", "/etc/sysupdate.d:/run/sysupdate.d:/usr/local/lib/sysupdate.d:/usr/lib/sysupdate.d"), ":")
	suffix := h.Env("SYSUPDATE_ARCHIVE_SUFFIX", ".disabled")
	timeout := 20 * time.Second
	if secs, err := strconv.Atoi(h.Getenv("SYSUPDATE_FETCH_TIMEOUT")); err == nil && secs > 0 {
		timeout = time.Duration(secs) * time.Second
	}

	if !sys.IsDir(etcDir) {
		info(h, "no %s directory; nothing to do", etcDir)
		return 0
	}

	tmp, err := os.MkdirTemp("", "bluefin-sysupdate-migrate.")
	if err != nil {
		h.Eprintf("bluefin-sysupdate-migrate: %v\n", err)
		return 1
	}
	defer os.RemoveAll(tmp)
	gnupg := filepath.Join(tmp, "gnupg")
	if err := os.Mkdir(gnupg, 0o700); err != nil {
		h.Eprintf("bluefin-sysupdate-migrate: %v\n", err)
		return 1
	}
	client := *HTTPClient
	client.Timeout = timeout
	f := &fetcher{client: &client, ring: keyring(h), tmp: tmp, gnupg: gnupg, cache: map[string]string{}}

	state, seen, err := collectFeatureState(h, f, libDirs)
	if err != nil {
		h.Eprintf("bluefin-sysupdate-migrate: %v\n", err)
		return 1
	}

	changed := 0
	for _, dir := range sys.Glob(etcDir, "*.feature.d") {
		name := strings.TrimSuffix(filepath.Base(dir), ".feature.d")
		if seen[name] && state[name] != stateNo {
			continue
		}
		archive := dir + suffix
		if sys.Exists(archive) {
			warn(h, "feature %s already archived as %s%s; leaving it in place", name, name, suffix)
			continue
		}
		if err := os.Rename(dir, archive); err != nil {
			h.Eprintf("bluefin-sysupdate-migrate: %v\n", err)
			return 1
		}
		info(h, "archived %s -> %s: enabled feature %s is not in the release manifest and would otherwise make systemd-sysupdate report 'No update needed'", dir, archive, name)
		changed++
	}

	// A release that ships the feature again restores the operator's opt-in.
	for _, dir := range sys.Glob(etcDir, "*.feature.d"+suffix) {
		name := strings.TrimSuffix(filepath.Base(dir), ".feature.d"+suffix)
		if state[name] != stateYes {
			continue
		}
		active := strings.TrimSuffix(dir, suffix)
		if sys.Exists(active) {
			warn(h, "feature %s has both an active and an archived drop-in; leaving the archive in place", name)
			continue
		}
		if err := os.Rename(dir, active); err != nil {
			h.Eprintf("bluefin-sysupdate-migrate: %v\n", err)
			return 1
		}
		info(h, "restored %s from %s: feature %s is in the release manifest again", active, dir, name)
		changed++
	}

	if changed == 0 {
		info(h, "no deprecated sysupdate features found; the next update is unaffected")
	}
	return 0
}
