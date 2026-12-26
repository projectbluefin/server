package conf

import "testing"

func FuzzParse(f *testing.F) {
	f.Add([]byte("HOMELAB_ROLE=control-plane\nHOMELAB_CLUSTER_NAME=\"dogfood\"\n# comment\nmalformed line\nexport FOO='bar'\n"))
	f.Add([]byte(""))
	f.Add([]byte("   =   \nkey=val\n;semicolon\n"))
	f.Fuzz(func(t *testing.T, data []byte) {
		_ = Parse(data)
	})
}
