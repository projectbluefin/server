#!/usr/bin/env python3
"""Sync derived SHA-256 and commit pins after a version bump.

Renovate owns version discovery, release-age cooldowns, grouping, and pull
requests. When Renovate bumps a version variable, tag, or URL in this
repository, its `postUpgradeTasks` hook runs:

    python3 .github/scripts/sync-pins.py --changed

Humans can also bump a single component manually:

    python3 .github/scripts/sync-pins.py apply <component> --version <ver>

Checksum strategy (keeps the shared self-hosted Renovate runner fast):
  - When an upstream publishes an official checksum file (.sha256, .sha256sum,
    checksums.txt, sha256sums.asc, or PyPI JSON digests.sha256), read and
    validate that file directly (~1 KB). BuildStream itself downloads and
    verifies every `ref:` SHA-256 during the PR's `build` job.
  - When an upstream publishes no checksum file, or when `--verify-download` is
    passed, stream-hash the downloaded archive/binary.

Stdlib only. GITHUB_TOKEN or GH_TOKEN, if set, is sent to api.github.com only.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[2]
TIMEOUT = 60
RETRIES = 2
RETRY_DELAY = 10

URL_LINE_RE = re.compile(r"^\s*(?:-\s+)?url:\s*(?P<url>\S+)\s*$")
VARIABLE_RE = re.compile(r'^\s+(?P<name>[A-Za-z][\w-]*):\s*["\']?(?P<value>[^"\'\s]+)["\']?\s*(?:#.*)?$', re.MULTILINE)
ALIAS_RE = re.compile(r"^\s+(?P<name>[A-Za-z][\w-]*):\s*(?P<url>https://\S+)\s*$", re.MULTILINE)
SUMS_LINE_RE = re.compile(r"^(?P<sha>[0-9a-fA-F]{64})(?:\s+\*?(?P<name>\S+))?$")
COMMIT_RE = re.compile(r"[0-9a-f]{40}")


class SyncError(Exception):
    pass


def _request(
    url: str,
    read: Callable[[http.client.HTTPResponse], Any],
    method: str = "GET",
    extra: dict[str, str] | None = None,
) -> Any:
    headers = {"User-Agent": "projectbluefin-server-sync-pins", **(extra or {})}
    if url.startswith("https://api.github.com/"):
        headers["Accept"] = "application/vnd.github+json"
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if token:
            # Never sent on asset downloads: redirects hit object storage.
            headers["Authorization"] = f"Bearer {token}"
    for attempt in range(RETRIES + 1):
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers=headers, method=method), timeout=TIMEOUT
            ) as response:
                return read(response)
        except urllib.error.HTTPError as err:
            err.close()
            error = SyncError(f"{method} {url}: HTTP {err.code}")
            transient = err.code >= 500
        except urllib.error.URLError as err:
            error, transient = SyncError(f"{method} {url}: {err.reason}"), True
        except (OSError, http.client.HTTPException) as err:
            error, transient = SyncError(f"{method} {url}: {str(err) or type(err).__name__}"), True
        if not transient or attempt == RETRIES:
            raise error from None
        time.sleep(RETRY_DELAY * (attempt + 1))
    raise AssertionError("unreachable")


def _get(url: str) -> bytes:
    body = _request(url, lambda response: response.read())
    assert isinstance(body, bytes)
    return body


def _download_sha256(url: str) -> str:
    def _hash(response: http.client.HTTPResponse) -> str:
        digest = hashlib.sha256()
        read_bytes = 0
        while chunk := response.read(1 << 20):
            digest.update(chunk)
            read_bytes += len(chunk)
        remaining = getattr(response, "length", None)
        if remaining:
            raise http.client.HTTPException(f"incomplete read ({read_bytes} bytes read, {remaining} more expected)")
        return digest.hexdigest()

    result = _request(url, _hash)
    assert isinstance(result, str)
    return result


class Tree:
    """Repository files, read on first use and written back only by save()."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self._text: dict[str, str] = {}
        self._original: dict[str, str] = {}

    def __getitem__(self, path: str) -> str:
        if path not in self._text:
            try:
                text = (self.root / path).read_text(encoding="utf-8")
            except FileNotFoundError:
                raise SyncError(f"{path}: file not found") from None
            self._text[path] = self._original[path] = text
        return self._text[path]

    def __setitem__(self, path: str, text: str) -> None:
        self[path]
        self._text[path] = text

    def glob(self, *patterns: str) -> list[str]:
        return sorted({p.relative_to(self.root).as_posix() for pattern in patterns for p in self.root.glob(pattern)})

    def save(self) -> list[str]:
        changed = sorted(path for path, text in self._text.items() if text != self._original[path])
        for path in changed:
            (self.root / path).write_text(self._text[path], encoding="utf-8")
        return changed


class Pin(NamedTuple):
    path: str
    anchor: str
    key: str
    url: str
    sums: str
    standalone_key: bool = False

    @property
    def asset(self) -> str:
        return urllib.parse.unquote(self.url.rsplit("/", 1)[1])


def _key_in_mapping(lines: list[str], start: int, column: int, key: str) -> int | None:
    for j in range(start + 1, len(lines)):
        text = lines[j].strip()
        if not text or text.startswith("#"):
            continue
        indent = len(lines[j]) - len(lines[j].lstrip())
        if indent < column:
            return None
        if indent == column and re.match(rf"{re.escape(key)}:\s*\S+\s*$", text):
            return j
    return None


def _checksum_lines(lines: list[str], pin: Pin) -> list[int]:
    if pin.standalone_key:
        found = [i for i, line in enumerate(lines) if re.match(rf"^\s*{re.escape(pin.key)}:\s*\S+\s*$", line)]
        if len(found) != 1:
            raise SyncError(f"{pin.path}: expected exactly one `{pin.key}:` line, found {len(found)}")
        return found
    found = []
    for i, line in enumerate(lines):
        match = URL_LINE_RE.match(line)
        if not match or match["url"] != pin.anchor:
            continue
        j = _key_in_mapping(lines, i, line.index("url:"), pin.key)
        if j is None:
            raise SyncError(f"{pin.path}: no `{pin.key}:` in the mapping of `url: {pin.anchor}`")
        found.append(j)
    if not found:
        raise SyncError(f"{pin.path}: no `url: {pin.anchor}`")
    return found


def read_pin(tree: Tree, pin: Pin) -> str:
    lines = tree[pin.path].splitlines(keepends=True)
    raw = {lines[i].split(":", 1)[1].strip() for i in _checksum_lines(lines, pin)}
    if len(raw) != 1:
        raise SyncError(f"{pin.path}: `url: {pin.anchor}` is pinned to different checksums: {sorted(raw)}")
    value = raw.pop()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]
    return value


def write_pin(tree: Tree, pin: Pin, value: str) -> None:
    lines = tree[pin.path].splitlines(keepends=True)
    pat = re.compile(rf"^(\s*{re.escape(pin.key)}:\s*)(\S+)")
    for i in _checksum_lines(lines, pin):
        lines[i] = pat.sub(lambda m: m[1] + (f'"{value}"' if m[2].startswith('"') else value), lines[i], count=1)
    tree[pin.path] = "".join(lines)


def _variable(tree: Tree, path: str, name: str) -> re.Match[str]:
    matches = [m for m in VARIABLE_RE.finditer(tree[path]) if m["name"] == name]
    if len(matches) != 1:
        raise SyncError(f"{path}: expected exactly one `{name}:`, found {len(matches)}")
    return matches[0]


def _set_variable(tree: Tree, path: str, name: str, value: str) -> None:
    match = _variable(tree, path, name)
    text = tree[path]
    tree[path] = text[: match.start("value")] + value + text[match.end("value") :]


def _expand(template: str, variables: dict[str, str], aliases: dict[str, str], where: str) -> str:
    for _ in range(len(variables) + 1):
        refs = re.findall(r"%\{([A-Za-z][\w-]*)\}", template)
        if not refs:
            break
        for ref in refs:
            if ref not in variables:
                raise SyncError(f"{where}: `{template}` uses undefined variable %{{{ref}}}")
            template = template.replace("%{" + ref + "}", variables[ref])
    else:
        raise SyncError(f"{where}: circular variable reference in `{template}`")
    alias, _, rest = template.partition(":")
    if alias in aliases:
        template = aliases[alias] + rest
    if not template.startswith("https://"):
        raise SyncError(f"{where}: `{template}` does not resolve to an https:// URL")
    return template


def published_sha256(text: str, asset: str, url: str) -> str:
    """Extract the sha256 for `asset` from a bare digest or sha256sum file."""
    named: dict[str, set[str]] = {}
    bare: list[str] = []
    for line in text.splitlines():
        match = SUMS_LINE_RE.match(line.strip())
        if not match:
            continue
        if match["name"]:
            named.setdefault(match["name"].rsplit("/", 1)[-1], set()).add(match["sha"].lower())
        else:
            bare.append(match["sha"].lower())
    if named:
        digests = named.get(asset, set())
        if len(digests) != 1:
            raise SyncError(f"{url} lists {len(digests)} sha256 for {asset}")
        return digests.pop()
    if len(bare) == 1:
        return bare[0]
    raise SyncError(f"{url} is not a sha256 checksum file for {asset}")


def _remote_refs(url: str, *patterns: str) -> dict[str, str]:
    command = ["git", "ls-remote", url, *patterns]
    try:
        listing = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        ).stdout
    except (OSError, subprocess.SubprocessError) as err:
        detail = getattr(err, "stderr", None) or err
        raise SyncError(f"{' '.join(command)}: {str(detail).strip()}") from None
    refs: dict[str, str] = {}
    for line in listing.splitlines():
        oid, _, name = line.partition("\t")
        refs[name] = oid
    return refs


def _git_tag_commit(url: str, tag: str) -> str:
    ref = f"refs/tags/{tag}"
    refs = _remote_refs(url, ref, ref + "^{}")
    commit = refs.get(ref + "^{}") or refs.get(ref)
    if commit is None:
        raise SyncError(f"{url} has no {ref}")
    if not COMMIT_RE.fullmatch(commit):
        raise SyncError(f"{url}: {ref} is `{commit}`, not a commit id")
    return commit


class Component:
    name: str
    version_re: str = r"(\d+\.\d+\.\d+)"
    watch_files: tuple[str, ...] = ()

    def current(self, tree: Tree) -> str:
        raise NotImplementedError

    def set_version(self, tree: Tree, version: str) -> None:
        raise NotImplementedError

    def verify(self, tree: Tree, *, verify_download: bool = False) -> None:
        raise NotImplementedError

    def parse(self, version: str) -> tuple[str, ...]:
        match = re.fullmatch(self.version_re, version)
        if not match:
            raise SyncError(f"{self.name}: `{version}` does not match {self.version_re}")
        return match.groups()

    def version_changed(self, tree: Tree, head_text: Callable[[str], str | None]) -> bool:
        """True if this component's version differs from HEAD."""
        return False


class BstComponent(Component):
    """Version variable(s) in an include or element; sha256 pin(s) in an element or include."""

    def __init__(
        self,
        name: str,
        sums: str,
        include: str,
        variables: tuple[str, ...],
        element: str,
        marker: str,
        *,
        version_re: str | None = None,
        version_fmt: str = "{0}",
        element_variables: Iterable[str] = (),
        download_only: bool = False,
    ) -> None:
        self.name = name
        self.sums = sums
        self.include = include
        self.variables = variables
        self.element = element
        self.marker = marker
        self.version_re = version_re or Component.version_re
        self.version_fmt = version_fmt
        self.element_variables = tuple(element_variables)
        self.download_only = download_only
        self.watch_files = (include,)

    def current(self, tree: Tree) -> str:
        return self.version_fmt.format(*(_variable(tree, self.include, v)["value"] for v in self.variables))

    def set_version(self, tree: Tree, version: str) -> None:
        for name, value in zip(self.variables, self.parse(version), strict=True):
            _set_variable(tree, self.include, name, value)

    def version_changed(self, tree: Tree, head_text: Callable[[str], str | None]) -> bool:
        old_text = head_text(self.include)
        if old_text is None:
            return False
        new_vals = [(_variable(tree, self.include, v)["value"]) for v in self.variables]
        old_vals = []
        for v in self.variables:
            matches = [m["value"] for m in VARIABLE_RE.finditer(old_text) if m["name"] == v]
            if len(matches) != 1:
                return True
            old_vals.append(matches[0])
        return new_vals != old_vals

    def _sums(self, url: str, version: str) -> str:
        return self.sums.format(url=url, dir=url.rsplit("/", 1)[0], version=version)

    def pins(self, tree: Tree) -> list[Pin]:
        variables = {m["name"]: m["value"] for m in VARIABLE_RE.finditer(tree[self.include])}
        for name in self.element_variables:
            variables[name] = _variable(tree, self.element, name)["value"]
        aliases = {m["name"]: m["url"] for m in ALIAS_RE.finditer(tree["include/aliases.yml"])}
        version = self.current(tree)
        pins: list[Pin] = []
        for line in tree[self.element].splitlines():
            match = URL_LINE_RE.match(line)
            if match and self.marker in match["url"]:
                url = _expand(match["url"], variables, aliases, self.element)
                sums_url = url if self.download_only else self._sums(url, version)
                pins.append(Pin(self.element, match["url"], "ref", url, sums_url))
        if not pins:
            raise SyncError(f"{self.element}: no source url contains {self.marker}")
        return pins

    def verify(self, tree: Tree, *, verify_download: bool = False) -> None:
        sums_cache: dict[str, str] = {}
        hashed: dict[str, str] = {}
        for pin in self.pins(tree):
            if pin.sums == pin.url:
                if pin.url not in hashed:
                    hashed[pin.url] = _download_sha256(pin.url)
                sha = hashed[pin.url]
            else:
                if pin.sums not in sums_cache:
                    sums_cache[pin.sums] = _get(pin.sums).decode("utf-8", "replace")
                sha = published_sha256(sums_cache[pin.sums], pin.asset, pin.sums)
                if verify_download:
                    if pin.url not in hashed:
                        hashed[pin.url] = _download_sha256(pin.url)
                    if hashed[pin.url] != sha:
                        raise SyncError(f"{pin.url} hashes to {hashed[pin.url]}, but {pin.sums} says {sha}")
            write_pin(tree, pin, sha)


class K0sComponent(BstComponent):
    """k0s uses `k0s-release: "X.Y.Z+k0s.N"` for Renovate, synced into k0s-k8s-version & k0s-patch."""

    def __init__(self) -> None:
        super().__init__(
            "k0s",
            "{dir}/sha256sums.txt",
            include="include/k0s.yml",
            variables=("k0s-k8s-version", "k0s-patch"),
            element="elements/k0s/k0s-bin.bst",
            marker="%{k0s-upstream-tag}",
            version_re=r"(\d+\.\d+\.\d+)\+k0s\.(\d+)",
            version_fmt="{0}+k0s.{1}",
        )

    def current(self, tree: Tree) -> str:
        return _variable(tree, self.include, "k0s-release")["value"]

    def set_version(self, tree: Tree, version: str) -> None:
        k8s_ver, patch = self.parse(version)
        _set_variable(tree, self.include, "k0s-release", version)
        _set_variable(tree, self.include, "k0s-k8s-version", k8s_ver)
        _set_variable(tree, self.include, "k0s-patch", patch)

    def version_changed(self, tree: Tree, head_text: Callable[[str], str | None]) -> bool:
        old_text = head_text(self.include)
        if old_text is None:
            return False
        new_rel = _variable(tree, self.include, "k0s-release")["value"]
        matches = [m["value"] for m in VARIABLE_RE.finditer(old_text) if m["name"] == "k0s-release"]
        return len(matches) != 1 or matches[0] != new_rel

    def verify(self, tree: Tree, *, verify_download: bool = False) -> None:
        k8s_ver, patch = self.parse(self.current(tree))
        _set_variable(tree, self.include, "k0s-k8s-version", k8s_ver)
        _set_variable(tree, self.include, "k0s-patch", patch)
        super().verify(tree, verify_download=verify_download)


class StandaloneShaComponent(BstComponent):
    """BstComponent whose sha256 pin(s) live in standalone include variables."""

    def __init__(
        self,
        name: str,
        sums: str,
        include: str,
        version_var: str,
        element: str,
        marker: str,
        atoms: dict[str, str],
        *,
        version_re: str | None = None,
        element_variables: Iterable[str] = (),
        download_only: bool = False,
    ) -> None:
        super().__init__(
            name,
            sums,
            include=include,
            variables=(version_var,),
            element=element,
            marker=marker,
            version_re=version_re,
            element_variables=element_variables,
            download_only=download_only,
        )
        self.atoms = atoms

    def pins(self, tree: Tree) -> list[Pin]:
        pins: list[Pin] = []
        for pin in super().pins(tree):
            if len(self.atoms) == 1:
                atom = next(iter(self.atoms.values()))
                pins.append(Pin(self.include, "", atom, pin.url, pin.sums, standalone_key=True))
                continue
            matched = [atom for needle, atom in self.atoms.items() if needle in pin.asset]
            if len(matched) != 1:
                raise SyncError(f"{self.element}: cannot tell the architecture of {pin.url}")
            pins.append(Pin(self.include, "", matched[0], pin.url, pin.sums, standalone_key=True))
        if len(pins) != len(self.atoms):
            raise SyncError(f"{self.element}: expected {len(self.atoms)} pins for {self.name}, found {len(pins)}")
        return pins


class KernelLTSComponent(StandaloneShaComponent):
    def __init__(self) -> None:
        super().__init__(
            "linux-lts",
            "",
            include="include/linux-lts.yml",
            version_var="linux-lts-version",
            element="elements/kernel/linux-lts.bst",
            marker="%{linux-lts-version}",
            atoms={"": "linux-lts-sha256"},
        )

    def pins(self, tree: Tree) -> list[Pin]:
        pins = BstComponent.pins(self, tree)
        if len(pins) != 1:
            raise SyncError(f"{self.element}: expected one source url with {self.marker}, found {len(pins)}")
        major = self.current(tree).split(".", 1)[0]
        sums_url = f"https://www.kernel.org/pub/linux/kernel/v{major}.x/sha256sums.asc"
        return [Pin(self.include, "", "linux-lts-sha256", pins[0].url, sums_url, standalone_key=True)]


class GitTagComponent(Component):
    """Source fetched with git at a release tag, pinned by version + commit atoms."""

    def __init__(self, name: str, repo: str, include: str, element: str, *, tag_prefix: str = "v") -> None:
        self.name = name
        self.repo = repo
        self.include = include
        self.element = element
        self.tag_prefix = tag_prefix
        self.version_variable = f"{name}-version"
        self.commit_variable = f"{name}-commit"
        self.git_url = f"https://github.com/{repo}.git"
        self.watch_files = (include,)

    def current(self, tree: Tree) -> str:
        return _variable(tree, self.include, self.version_variable)["value"]

    def set_version(self, tree: Tree, version: str) -> None:
        (value,) = self.parse(version)
        _set_variable(tree, self.include, self.version_variable, value)

    def version_changed(self, tree: Tree, head_text: Callable[[str], str | None]) -> bool:
        old_text = head_text(self.include)
        if old_text is None:
            return False
        new_val = self.current(tree)
        matches = [m["value"] for m in VARIABLE_RE.finditer(old_text) if m["name"] == self.version_variable]
        return len(matches) != 1 or matches[0] != new_val

    def _pin(self, tree: Tree) -> Pin:
        tag = urllib.parse.quote(f"{self.tag_prefix}{self.current(tree)}")
        api = f"https://api.github.com/repos/{self.repo}/commits/refs/tags/{tag}"
        return Pin(self.include, "", self.commit_variable, self.git_url, api, standalone_key=True)

    def verify(self, tree: Tree, *, verify_download: bool = False) -> None:
        pin = self._pin(tree)
        tag = f"{self.tag_prefix}{self.current(tree)}"
        from_api = json.loads(_get(pin.sums)).get("sha", "")
        if not COMMIT_RE.fullmatch(from_api):
            raise SyncError(f"{pin.sums} gives no commit id for {tag}")
        from_git = _git_tag_commit(pin.url, tag)
        if from_api != from_git:
            raise SyncError(f"{pin.sums} says {tag} is {from_api}, but {pin.url} says {from_git}")
        write_pin(tree, pin, from_api)


class HomebrewComponent(GitTagComponent):
    """Homebrew seed: resolves brew commit AND vendors matching portable-ruby version + sha256s."""

    def __init__(self) -> None:
        super().__init__("homebrew", "Homebrew/brew", "include/homebrew.yml", "elements/homebrew/seed.bst", tag_prefix="")

    def verify(self, tree: Tree, *, verify_download: bool = False) -> None:
        super().verify(tree, verify_download=verify_download)
        commit = read_pin(tree, self._pin(tree))
        raw = f"https://raw.githubusercontent.com/Homebrew/brew/{commit}/Library/Homebrew/vendor"
        ruby_ver = _get(f"{raw}/portable-ruby-version").decode("utf-8").strip()
        if not re.fullmatch(r"\d+\.\d+\.\d+(?:_\d+)?", ruby_ver):
            raise SyncError(f"homebrew: unexpected portable-ruby-version `{ruby_ver}`")
        def _ruby_sha(name: str, label: str) -> str:
            text = _get(f"{raw}/{name}").decode("utf-8")
            match = re.search(r"^ruby_SHA=([0-9a-fA-F]{64})\s*$", text, re.MULTILINE)
            sha = match.group(1).lower() if match else text.strip().split()[0].lower()
            if not re.fullmatch(r"[0-9a-f]{64}", sha):
                raise SyncError(f"homebrew: unexpected portable-ruby {label} sha256 `{sha}`")
            return sha

        ruby_x86 = _ruby_sha("portable-ruby-x86_64-linux", "x86_64")
        ruby_arm = _ruby_sha("portable-ruby-arm64-linux", "arm64")
        _set_variable(tree, self.include, "homebrew-portable-ruby-version", ruby_ver)
        for key, val in (
            ("homebrew-portable-ruby-x86-64-sha256", ruby_x86),
            ("homebrew-portable-ruby-arm64-sha256", ruby_arm),
        ):
            pin = Pin(self.include, "", key, f"{raw}/{key}", f"{raw}/{key}", standalone_key=True)
            write_pin(tree, pin, val)


class ArchiveTagComponent(StandaloneShaComponent):
    """Archive whose upstream publishes no checksum file; confirms tag and hashes download."""

    def __init__(
        self,
        name: str,
        tag_prefix: str,
        include: str,
        element: str,
        *,
        repo: str = "",
        git_url: str = "",
        version_re: str | None = None,
    ) -> None:
        super().__init__(
            name,
            "{url}",
            include=include,
            version_var=f"{name}-version",
            element=element,
            marker=f"%{{{name}-version}}",
            atoms={"": f"{name}-sha256"},
            version_re=version_re,
            download_only=True,
        )
        self.git_url = git_url or f"https://github.com/{repo}.git"
        self.tag_prefix = tag_prefix

    def verify(self, tree: Tree, *, verify_download: bool = False) -> None:
        _git_tag_commit(self.git_url, self.tag_prefix + self.current(tree))
        super().verify(tree, verify_download=True)


class PyPIJunctionComponent(Component):
    """BuildStream plugin junction fetched from PyPI; syncs sdist filename and sha256 from PyPI JSON API."""

    def __init__(self, name: str, package: str, element: str) -> None:
        self.name = name
        self.package = package
        self.element = element
        self.watch_files = (element,)
        stem_re = re.escape(package).replace(r"\-", "[-_]")
        self.url_re = re.compile(
            rf"(?P<head>pypi:source/{re.escape(package[0])}/{re.escape(package)}/{stem_re}-)"
            rf"(?P<version>\d+\.\d+\.\d+)(?P<tail>\.tar\.gz)"
        )

    def current(self, tree: Tree) -> str:
        match = self.url_re.search(tree[self.element])
        if not match:
            raise SyncError(f"{self.element}: no PyPI URL for {self.package}")
        return match["version"]

    def set_version(self, tree: Tree, version: str) -> None:
        self.parse(version)
        tree[self.element] = self.url_re.sub(lambda m: m["head"] + version + m["tail"], tree[self.element], count=1)

    def version_changed(self, tree: Tree, head_text: Callable[[str], str | None]) -> bool:
        old_text = head_text(self.element)
        if old_text is None:
            return False
        old_m = self.url_re.search(old_text)
        return old_m is None or old_m["version"] != self.current(tree)

    def verify(self, tree: Tree, *, verify_download: bool = False) -> None:
        version = self.current(tree)
        match = self.url_re.search(tree[self.element])
        assert match is not None
        anchor = match[0]
        prefix, filename = anchor.rsplit("/", 1)
        api = f"https://pypi.org/pypi/{self.package}/{version}/json"
        data = json.loads(_get(api))
        sdists = [entry for entry in data.get("urls", []) if entry.get("packagetype") == "sdist"]
        chosen = next((e for e in sdists if e.get("filename") == filename), None)
        if chosen is None:
            for entry in sdists:
                cand = str(entry.get("filename", ""))
                cand_match = self.url_re.fullmatch(f"{prefix}/{cand}")
                if cand_match and cand_match["version"] == version:
                    chosen = entry
                    break
        sha = chosen.get("digests", {}).get("sha256", "") if chosen else ""
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise SyncError(f"{api}: no sha256 digest found for sdist {filename}")
        assert chosen is not None
        new_anchor = f"{prefix}/{chosen['filename']}"
        if new_anchor != anchor:
            tree[self.element] = tree[self.element][: match.start()] + new_anchor + tree[self.element][match.end() :]
            anchor = new_anchor
        if verify_download:
            aliases = {m["name"]: m["url"] for m in ALIAS_RE.finditer(tree["include/aliases.yml"])}
            download_url = _expand(anchor, {}, aliases, self.element)
            got = _download_sha256(download_url)
            if got != sha:
                raise SyncError(f"{download_url} hashes to {got}, but {api} says {sha}")
        pin = Pin(self.element, anchor, "ref", api, api)
        write_pin(tree, pin, sha)


class OrasComponent(Component):
    """The Justfile's ORAS image tag plus every setup-oras url and checksum."""

    name = "oras"
    sums = "{dir}/oras_{version}_checksums.txt"
    WORKFLOWS = (".github/workflows/*.yml", ".github/workflows/*.yaml")
    IMAGE_RE = re.compile(
        r"(?P<head>ghcr\.io/oras-project/oras:v)(?P<version>\d+\.\d+\.\d+)@(?P<digest>sha256:[0-9a-f]{64})(?![\w.])"
    )
    REGISTRY = "https://ghcr.io"
    IMAGE = "oras-project/oras"
    INDEX_TYPES = "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json"
    URL_RE = re.compile(
        r"https://github\.com/oras-project/oras/releases/download/"
        r"v(?P<tag>\d+\.\d+\.\d+)/oras_(?P<version>\d+\.\d+\.\d+)_linux_amd64\.tar\.gz"
    )
    watch_files = ("Justfile",)

    def _justfile_version(self, text: str) -> str:
        versions = {m["version"] for m in self.IMAGE_RE.finditer(text)}
        if len(versions) != 1:
            raise SyncError("Justfile: expected exactly one ghcr.io/oras-project/oras:vX.Y.Z@sha256:... image")
        return versions.pop()

    def current(self, tree: Tree) -> str:
        return self._justfile_version(tree["Justfile"])

    def set_version(self, tree: Tree, version: str) -> None:
        self.parse(version)
        tree["Justfile"] = self.IMAGE_RE.sub(lambda m: m["head"] + version + "@" + m["digest"], tree["Justfile"])

    def version_changed(self, tree: Tree, head_text: Callable[[str], str | None]) -> bool:
        old_text = head_text("Justfile")
        if old_text is None:
            return False
        try:
            return self._justfile_version(old_text) != self.current(tree)
        except SyncError:
            return True

    def verify(self, tree: Tree, *, verify_download: bool = False) -> None:
        version = self.current(tree)
        new_url = f"https://github.com/oras-project/oras/releases/download/v{version}/oras_{version}_linux_amd64.tar.gz"
        sums_url = f"https://github.com/oras-project/oras/releases/download/v{version}/oras_{version}_checksums.txt"
        sums_text = _get(sums_url).decode("utf-8", "replace")
        asset = f"oras_{version}_linux_amd64.tar.gz"
        sha = published_sha256(sums_text, asset, sums_url)
        if verify_download:
            got = _download_sha256(new_url)
            if got != sha:
                raise SyncError(f"{new_url} hashes to {got}, but {sums_url} says {sha}")
        for path in tree.glob(*self.WORKFLOWS):
            if not self.URL_RE.search(tree[path]):
                continue
            tree[path] = self.URL_RE.sub(new_url, tree[path])
            pin = Pin(path, new_url, "checksum", new_url, sums_url)
            write_pin(tree, pin, sha)

        url = f"{self.REGISTRY}/v2/{self.IMAGE}/manifests/v{version}"
        scope = urllib.parse.urlencode({"scope": f"repository:{self.IMAGE}:pull", "service": "ghcr.io"})
        token = json.loads(_get(f"{self.REGISTRY}/token?{scope}")).get("token", "")
        if not token:
            raise SyncError(f"{self.REGISTRY}: no anonymous pull token for {self.IMAGE}")
        manifest, served = _request(
            url,
            lambda response: (response.read(), getattr(response, "headers", {}).get("Docker-Content-Digest")),
            extra={"Accept": self.INDEX_TYPES, "Authorization": f"Bearer {token}"},
        )
        assert isinstance(manifest, bytes)
        digest = "sha256:" + hashlib.sha256(manifest).hexdigest()
        if served and served != digest:
            raise SyncError(f"{url}: Docker-Content-Digest {served}, but the manifest hashes to {digest}")
        if json.loads(manifest).get("mediaType") not in self.INDEX_TYPES.split(", "):
            raise SyncError(f"{url}: not a multi-arch index")
        tree["Justfile"] = self.IMAGE_RE.sub(lambda m: m["head"] + m["version"] + "@" + digest, tree["Justfile"])


COMPONENTS: dict[str, Component] = {
    c.name: c
    for c in (
        # kubeadm sysext
        BstComponent("kubernetes", "{url}.sha256", include="include/kubeadm.yml", variables=("kubernetes-version",), element="elements/kubeadm/kubeadm-bin.bst", marker="%{kubernetes-version}"),
        BstComponent("cri-tools", "{url}.sha256", include="include/kubeadm.yml", variables=("crictl-version",), element="elements/kubeadm/kubeadm-bin.bst", marker="%{crictl-version}"),
        BstComponent("containerd", "{url}.sha256sum", include="include/kubeadm.yml", variables=("containerd-version",), element="elements/kubeadm/kubeadm-bin.bst", marker="%{containerd-version}"),
        BstComponent("runc", "{dir}/runc.sha256sum", include="include/kubeadm.yml", variables=("runc-version",), element="elements/kubeadm/kubeadm-bin.bst", marker="%{runc-version}"),
        BstComponent("cni-plugins", "{url}.sha256", include="include/kubeadm.yml", variables=("cni-plugins-version",), element="elements/kubeadm/kubeadm-bin.bst", marker="%{cni-plugins-version}"),
        # k0s sysext
        K0sComponent(),
        # NVIDIA drivers + container toolkit
        StandaloneShaComponent(
            "nvidia-open-595",
            "{url}.sha256sum",
            include="include/nvidia.yml",
            version_var="nvidia-open-595-version",
            element="elements/nvidia/nvidia-open-595.bst",
            marker="%{nvidia-version}",
            atoms={"x86_64": "nvidia-open-595-x86-64-sha256", "aarch64": "nvidia-open-595-arm64-sha256"},
            version_re=r"(595\.\d+(?:\.\d+)?)",
            element_variables=("nvidia-version",),
        ),
        StandaloneShaComponent(
            "nvidia-open-620",
            "{url}.sha256sum",
            include="include/nvidia.yml",
            version_var="nvidia-open-620-version",
            element="elements/nvidia/nvidia-open-620.bst",
            marker="%{nvidia-version}",
            atoms={"x86_64": "nvidia-open-620-x86-64-sha256", "aarch64": "nvidia-open-620-arm64-sha256"},
            version_re=r"(620\.\d+(?:\.\d+)?)",
            element_variables=("nvidia-version",),
        ),
        GitTagComponent(
            "nvidia-container-toolkit",
            "NVIDIA/nvidia-container-toolkit",
            include="include/nvidia-container-toolkit.yml",
            element="elements/nvidia/nvidia-container-toolkit.bst",
        ),
        # Linux LTS kernel
        KernelLTSComponent(),
        # VPN / networking / data
        StandaloneShaComponent(
            "tailscale",
            "{url}.sha256",
            include="include/tailscale.yml",
            version_var="tailscale-version",
            element="elements/runtimes/tailscale-bin.bst",
            marker="%{tailscale-version}",
            atoms={"_amd64.tgz": "tailscale-x86-64-sha256", "_arm64.tgz": "tailscale-arm64-sha256"},
        ),
        StandaloneShaComponent(
            "netbird",
            "{dir}/netbird_{version}_checksums.txt",
            include="include/netbird.yml",
            version_var="netbird-version",
            element="elements/runtimes/netbird-bin.bst",
            marker="%{netbird-version}",
            atoms={"_linux_amd64.tar.gz": "netbird-x86-64-sha256", "_linux_arm64.tar.gz": "netbird-arm64-sha256"},
        ),
        BstComponent(
            "iana-etc",
            "{url}.sha256",
            include="elements/bluefin-server/iana-etc.bst",
            variables=("iana-etc-version",),
            element="elements/bluefin-server/iana-etc.bst",
            marker="%{iana-etc-version}",
            version_re=r"(\d{8})",
        ),
        # Host runtimes (include/runtimes.yml)
        BstComponent("docker", "{url}", include="include/runtimes.yml", variables=("docker-version",), element="elements/runtimes/docker-bin.bst", marker="%{docker-version}", download_only=True),
        BstComponent("docker-compose", "{url}.sha256", include="include/runtimes.yml", variables=("docker-compose-version",), element="elements/runtimes/docker-bin.bst", marker="%{docker-compose-version}"),
        BstComponent("docker-buildx", "{dir}/checksums.txt", include="include/runtimes.yml", variables=("docker-buildx-version",), element="elements/runtimes/docker-bin.bst", marker="%{docker-buildx-version}"),
        BstComponent("slirp4netns", "{dir}/SHA256SUMS", include="include/runtimes.yml", variables=("slirp4netns-version",), element="elements/runtimes/docker-bin.bst", marker="%{slirp4netns-version}"),
        # Other sysexts & seeds
        StandaloneShaComponent(
            "nspawn-org",
            "{url}",
            include="include/nspawn.yml",
            version_var="nspawn-org-version",
            element="elements/runtimes/nspawn-org-bin.bst",
            marker="%{nspawn-org-version}",
            atoms={"-x86_64-linux.tar.gz": "nspawn-org-x86-64-sha256", "-aarch64-linux.tar.gz": "nspawn-org-arm64-sha256"},
            download_only=True,
        ),
        BstComponent(
            "zfs",
            "{url}",
            include="include/zfs.yml",
            variables=("zfs-version",),
            element="elements/zfs/openzfs.bst",
            marker="%{zfs-version}",
            download_only=True,
        ),
        BstComponent(
            "drbd",
            "{url}",
            include="elements/drbd/drbd.bst",
            variables=("drbd-version",),
            element="elements/drbd/drbd.bst",
            marker="%{drbd-version}",
            download_only=True,
        ),
        HomebrewComponent(),
        # Base / initrd / ignition
        ArchiveTagComponent(
            "intel-ucode",
            "microcode-",
            "include/microcode.yml",
            "elements/bluefin-server/initrd/initrd-microcode.bst",
            repo="intel/Intel-Linux-Processor-Microcode-Data-Files",
            version_re=r"(\d{8})",
        ),
        BstComponent(
            "shim",
            "{url}",
            include="elements/bluefin-server/shim.bst",
            variables=("shim-version",),
            element="elements/bluefin-server/shim.bst",
            marker="%{shim-version}",
            version_re=r"(\d+\.\d+(?:\.\d+)?)",
            download_only=True,
        ),
        BstComponent(
            "nfs-utils",
            "{dir}/sha256sums.asc",
            include="elements/bluefin-server/nfs-utils.bst",
            variables=("nfs-utils-version",),
            element="elements/bluefin-server/nfs-utils.bst",
            marker="%{nfs-utils-version}",
        ),
        BstComponent(
            "rpcbind",
            "{url}",
            include="elements/bluefin-server/rpcbind.bst",
            variables=("rpcbind-version",),
            element="elements/bluefin-server/rpcbind.bst",
            marker="%{rpcbind-version}",
            download_only=True,
        ),
        BstComponent(
            "gptfdisk",
            "{url}",
            include="elements/ignition/gptfdisk.bst",
            variables=("gptfdisk-version",),
            element="elements/ignition/gptfdisk.bst",
            marker="%{gptfdisk-version}",
            download_only=True,
        ),
        BstComponent(
            "ignition",
            "{url}",
            include="elements/ignition/ignition.bst",
            variables=("ignition-version",),
            element="elements/ignition/ignition.bst",
            marker="%{ignition-version}",
            version_re=r"(v\d+\.\d+\.\d+)",
            download_only=True,
        ),
        # AMD GPU stack
        ArchiveTagComponent(
            "amd-smi",
            "rocm-",
            "include/amd-smi.yml",
            "elements/amd/amd-smi.bst",
            repo="ROCm/amdsmi",
        ),
        ArchiveTagComponent(
            "libdrm-amdgpu",
            "libdrm-",
            "include/amd-smi.yml",
            "elements/amd/libdrm-amdgpu.bst",
            git_url="https://gitlab.freedesktop.org/mesa/drm.git",
        ),
        ArchiveTagComponent(
            "amd-ctk",
            "v",
            "include/amd-ctk.yml",
            "elements/amd/amd-ctk.bst",
            repo="ROCm/container-toolkit",
        ),
        ArchiveTagComponent(
            "amdgpu-top",
            "v",
            "include/amdgpu-top.yml",
            "elements/amd/amdgpu-top.bst",
            repo="Umio-Yasuno/amdgpu_top",
        ),
        # BuildStream plugin junctions (PyPI)
        PyPIJunctionComponent("buildstream-plugins", "buildstream-plugins", "elements/plugins/buildstream-plugins.bst"),
        PyPIJunctionComponent(
            "buildstream-plugins-community",
            "buildstream-plugins-community",
            "elements/plugins/buildstream-plugins-community.bst",
        ),
        # CI tooling
        OrasComponent(),
    )
}


def _git_head_text(root: Path, path: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "show", f"HEAD:{path}"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=False,
        )
    except OSError:
        return None
    return proc.stdout if proc.returncode == 0 else None


def _git_changed_files(root: Path) -> set[str]:
    proc = subprocess.run(
        ["git", "diff", "--name-only", "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=TIMEOUT,
        check=True,
    )
    return {line.strip() for line in proc.stdout.splitlines() if line.strip()}


def sync_changed(root: Path, *, verify_download: bool = False) -> list[str]:
    changed_files = _git_changed_files(root)
    if not changed_files:
        return []
    tree = Tree(root)
    head_cache: dict[str, str | None] = {}

    def head_text(path: str) -> str | None:
        if path not in head_cache:
            head_cache[path] = _git_head_text(root, path)
        return head_cache[path]

    targets = [
        component
        for component in COMPONENTS.values()
        if any(path in changed_files for path in component.watch_files)
        and component.version_changed(tree, head_text)
    ]
    if not targets:
        return []
    for component in targets:
        component.verify(tree, verify_download=verify_download)
        print(f"synced {component.name} -> {component.current(tree)}")
    return tree.save()


def apply_one(root: Path, name: str, version: str | None = None, *, verify_download: bool = False) -> list[str]:
    if name not in COMPONENTS:
        raise SyncError(f"unknown component: {name}")
    component = COMPONENTS[name]
    tree = Tree(root)
    if version is not None:
        component.set_version(tree, version)
    component.verify(tree, verify_download=verify_download)
    return tree.save()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--changed", action="store_true", help="sync pins for components modified vs HEAD")
    parser.add_argument("--verify-download", action="store_true", help="also download and hash assets with published sums")
    sub = parser.add_subparsers(dest="command")
    p_apply = sub.add_parser("apply", help="set one component version and sync its pins")
    p_apply.add_argument("component", choices=sorted(COMPONENTS))
    p_apply.add_argument("--version", required=False, help="target version (default: keep current version and refresh pins)")
    args = parser.parse_args(argv)

    try:
        if args.changed:
            files = sync_changed(ROOT, verify_download=args.verify_download)
        elif args.command == "apply":
            files = apply_one(ROOT, args.component, args.version, verify_download=args.verify_download)
        else:
            parser.error("pass --changed or apply <component>")
            return
    except SyncError as err:
        sys.exit(f"ERROR: {err}")

    for path in files:
        print(path)


if __name__ == "__main__":
    main()
