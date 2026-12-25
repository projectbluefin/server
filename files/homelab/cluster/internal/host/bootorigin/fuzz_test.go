package bootorigin

import "testing"

func FuzzPullURL(f *testing.F) {
	f.Add("verity:usr:https://example.com/bluefin/release/")
	f.Add("raw:name:http://10.0.2.2:8765/")
	f.Add("")
	f.Add(":http")
	f.Fuzz(func(t *testing.T, s string) {
		url, ok := pullURL(s)
		if ok && url == "" {
			t.Fatalf("pullURL(%q) returned ok=true with empty url", s)
		}
	})
}
