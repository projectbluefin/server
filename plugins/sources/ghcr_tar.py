"""tar source that fetches anonymous GHCR blobs with Bearer QQ== auth."""

import importlib.util
from pathlib import Path

import buildstream

_TAR_PATH = Path(buildstream.__file__).resolve().parent / "plugins" / "sources" / "tar.py"
_SPEC = importlib.util.spec_from_file_location("_bluefin_bst_tar", _TAR_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_TAR_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_TAR_MOD)
TarSource = _TAR_MOD.TarSource


class _GhcrAnonNetrc:
    """Minimal netrc stub supplying GHCR's anonymous pull bearer token."""

    def authenticators(self, host: str) -> tuple[str, str, str] | None:
        if host == "ghcr.io":
            return ("", "", "QQ==")
        return None


class GhcrTarSource(TarSource):  # type: ignore[misc]
    """TarSource variant for public ghcr.io blob URLs (e.g., Homebrew bottles)."""

    BST_MIN_VERSION = "2.0"

    def configure(self, node: object) -> None:
        super().configure(node)
        self.bearer_auth = True

    def _parse_netrc(self) -> _GhcrAnonNetrc:
        return _GhcrAnonNetrc()


def setup() -> type[GhcrTarSource]:
    return GhcrTarSource
