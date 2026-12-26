package channel

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/projectbluefin/server/files/homelab/cluster/internal/host/hosttest"
)

func TestReadDefaultsAndValidation(t *testing.T) {
	dir := t.TempDir()
	file := filepath.Join(dir, "channel")
	h := hosttest.New(map[string]string{"BLUEFIN_CHANNEL_FILE": file}, nil)

	ch, err := Read(h.Host)
	if err != nil || ch != Stable {
		t.Fatalf("missing file: got %q, %v", ch, err)
	}

	for _, tc := range []struct {
		content string
		want    string
		wantErr bool
	}{
		{"", Stable, false},
		{"  \n\t ", Stable, false},
		{"stable\n", Stable, false},
		{"  testing \n", Testing, false},
		{"nightly\n", "", true},
		{"testing\nextra\n", "", true},
	} {
		if err := os.WriteFile(file, []byte(tc.content), 0o644); err != nil {
			t.Fatal(err)
		}
		got, err := Read(h.Host)
		if tc.wantErr {
			if err == nil {
				t.Errorf("content %q: expected error, got %q", tc.content, got)
			}
			continue
		}
		if err != nil || got != tc.want {
			t.Errorf("content %q: got %q, %v; want %q", tc.content, got, err, tc.want)
		}
	}
}

func TestMainGetSetAndBannerRefresh(t *testing.T) {
	root := t.TempDir()
	file := filepath.Join(root, "etc/bluefin/channel")
	var calls []string
	h := hosttest.New(map[string]string{
		"BLUEFIN_ROOT":      root,
		"BLUEFIN_SYSTEMCTL": "sc",
	}, func(argv []string) (string, int) {
		calls = append(calls, strings.Join(argv, " "))
		return "", 0
	})

	if code := Main(h.Host, nil); code != 0 || h.Out.String() != "stable\n" {
		t.Fatalf("default get: code=%d out=%q err=%q", code, h.Out.String(), h.Err.String())
	}

	h.Out.Reset()
	if code := Main(h.Host, []string{"testing"}); code != 0 {
		t.Fatalf("set testing: code=%d err=%q", code, h.Err.String())
	}
	b, err := os.ReadFile(file)
	if err != nil || string(b) != "testing\n" {
		t.Fatalf("file=%q err=%v", string(b), err)
	}
	st, err := os.Stat(file)
	if err != nil || st.Mode().Perm() != 0o644 {
		t.Fatalf("mode=%v err=%v", st.Mode().Perm(), err)
	}
	wantCalls := "sc is-enabled --quiet bluefin-update-status.service\nsc start --no-block bluefin-update-status.service"
	if strings.Join(calls, "\n") != wantCalls {
		t.Fatalf("calls=%q want=%q", strings.Join(calls, "\n"), wantCalls)
	}

	h.Out.Reset()
	if code := Main(h.Host, nil); code != 0 || h.Out.String() != "testing\n" {
		t.Fatalf("testing get: code=%d out=%q", code, h.Out.String())
	}

	h.Out.Reset()
	calls = nil
	if code := Main(h.Host, []string{"stable"}); code != 0 {
		t.Fatalf("set stable: code=%d err=%q", code, h.Err.String())
	}
	if _, err := os.Stat(file); !os.IsNotExist(err) {
		t.Fatalf("expected channel file removed, err=%v", err)
	}
	if len(calls) != 2 {
		t.Fatalf("expected banner refresh on switch to stable, got %v", calls)
	}
}

func TestMainErrorsAndDisklessGuard(t *testing.T) {
	root := t.TempDir()
	file := filepath.Join(root, "etc/bluefin/channel")
	h := hosttest.New(map[string]string{"BLUEFIN_ROOT": root}, nil)

	if code := Main(h.Host, []string{"a", "b"}); code != 2 {
		t.Errorf("extra args: exit %d", code)
	}
	if code := Main(h.Host, []string{"bogus"}); code != 2 {
		t.Errorf("bad channel: exit %d", code)
	}

	if err := os.MkdirAll(filepath.Dir(file), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(file, []byte("invalid\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if code := Main(h.Host, nil); code != 1 {
		t.Errorf("invalid file on read: exit %d", code)
	}

	if err := os.MkdirAll(filepath.Join(root, "run/machines"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "run/machines/rootdisk.raw"), nil, 0o644); err != nil {
		t.Fatal(err)
	}
	if code := Main(h.Host, []string{"testing"}); code != 1 {
		t.Errorf("diskless set: exit %d", code)
	}
}
