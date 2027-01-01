"""tar source that fetches anonymous GHCR blobs with Bearer QQ== auth."""

import importlib.util
import os
import shutil
import urllib.error
import urllib.request
from pathlib import Path

import buildstream
from buildstream import SourceError, utils

_TAR_PATH = Path(buildstream.__file__).resolve().parent / "plugins" / "sources" / "tar.py"
_SPEC = importlib.util.spec_from_file_location("_bluefin_bst_tar", _TAR_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_TAR_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_TAR_MOD)
TarSource = _TAR_MOD.TarSource


class GhcrTarSource(TarSource):  # type: ignore[misc]
    """TarSource variant for public ghcr.io blob URLs (e.g., Homebrew bottles)."""

    BST_MIN_VERSION = "2.0"

    def _ensure_mirror(self, activity_name: str) -> str:
        with self.tempdir() as td:
            req = urllib.request.Request(
                self.url,
                headers={
                    "Accept": "*/*",
                    "User-Agent": "BuildStream/2",
                    "Authorization": "Bearer QQ==",
                },
            )
            local_file = os.path.join(td, "blob.tar.gz")
            try:
                with self.timed_activity(activity_name):
                    with urllib.request.urlopen(req, timeout=600) as resp, open(local_file, "wb") as dest:
                        shutil.copyfileobj(resp, dest)
                        length = resp.headers.get("Content-Length")
                        if length and dest.tell() < int(length):
                            raise SourceError(
                                f"{self}: Partial download from {self.url}: {dest.tell()}/{length}",
                                temporary=True,
                            )
            except (urllib.error.URLError, OSError) as e:
                raise SourceError(f"{self}: Error mirroring {self.url}: {e}", temporary=True) from e

            os.makedirs(self._mirror_dir, exist_ok=True)
            sha256 = utils.sha256sum(local_file)
            os.rename(local_file, self._get_mirror_file(sha256))
            return sha256


def setup() -> type[GhcrTarSource]:
    return GhcrTarSource
