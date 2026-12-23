package updatestatus

import (
	"os"
	"path/filepath"
	"sort"
	"strings"

	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/sys"
)

// orphanFeatures lists the features enabled by a drop-in in etcDir
// (<feature>.feature.d/*.conf with Enabled=true) that no transfer under
// libDirs declares in [Transfer] Features=. systemd-sysupdate cannot apply an
// update while such a feature is enabled, so the banner names it (#688).
// It reads local files only: a feature the release stopped shipping while old
// local transfers remain is pruned by bluefin-sysupdate-migrate instead.
func orphanFeatures(etcDir string, libDirs []string) []string {
	provided := map[string]bool{}
	for _, dir := range libDirs {
		for _, t := range sys.Glob(dir, "*.transfer") {
			data, err := os.ReadFile(t)
			if err != nil {
				continue
			}
			inTransfer := false
			for _, line := range sys.Lines(data, true) {
				line = sys.TrimSpace(line)
				if strings.HasPrefix(line, "[") {
					inTransfer = line == "[Transfer]"
					continue
				}
				if key, value := sys.SplitEq(line); inTransfer && sys.TrimSpace(key) == "Features" {
					for _, f := range strings.FieldsFunc(value, func(r rune) bool { return r == ',' || r == ' ' || r == '\t' }) {
						provided[f] = true
					}
				}
			}
		}
	}
	var orphans []string
	for _, d := range sys.Glob(etcDir, "*.feature.d") {
		name := strings.TrimSuffix(filepath.Base(d), ".feature.d")
		enabled := false
		for _, conf := range sys.Glob(d, "*.conf") {
			data, err := os.ReadFile(conf)
			if err != nil {
				continue
			}
			for _, line := range sys.Lines(data, true) {
				if key, value := sys.SplitEq(sys.TrimSpace(line)); sys.TrimSpace(key) == "Enabled" {
					switch sys.LowerASCII(sys.TrimSpace(value)) {
					case "1", "true", "yes", "on":
						enabled = true
					default:
						enabled = false
					}
				}
			}
		}
		if enabled && !provided[name] {
			orphans = append(orphans, name)
		}
	}
	sort.Strings(orphans)
	return orphans
}
