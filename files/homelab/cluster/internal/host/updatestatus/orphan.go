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
// libDirs declares in [Transfer] Features=, merged with any feature names
// recorded by bluefin-sysupdate-migrate in blockedFile when it could not
// archive a retired drop-in (for example because a .disabled copy already
// exists). It reads local files only (#688).
func orphanFeatures(etcDir string, libDirs []string, blockedFile string) []string {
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
	found := map[string]bool{}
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
			found[name] = true
		}
	}
	if blockedFile != "" {
		if data, err := os.ReadFile(blockedFile); err == nil {
			for _, line := range sys.Lines(data, true) {
				if name := sys.TrimSpace(line); name != "" {
					found[name] = true
				}
			}
		}
	}
	orphans := make([]string, 0, len(found))
	for name := range found {
		orphans = append(orphans, name)
	}
	sort.Strings(orphans)
	return orphans
}
