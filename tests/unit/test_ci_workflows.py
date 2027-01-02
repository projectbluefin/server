"""Contracts of the lightweight CI workflows and the Renovate pins they use.

- checks.yml reports on every pull request, merge group and push to main, so
  each of its jobs can be a required check.
- The unit workflow runs the tests of every Go module in the repository; the
  image build runs them too, and a failure found only there fails a release.
- pip installs come from the exactly pinned .github/requirements-ci.txt.
- renovate.json's regex managers match the pins as written today; a manager
  that silently matches nothing reports no updates rather than an error.
- The nightly build, the trackers and the weekly e2e run each open, update and close one
  tracking issue through .github/scripts/tracking-issue.sh.
"""


import importlib.util
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
REQUIREMENTS = ".github/requirements-ci.txt"
RENOVATE = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))


def workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def triggers(wf: dict) -> dict:
    # PyYAML reads the bare `on` key as boolean True.
    return wf.get("on", wf.get(True))


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


def all_workflows() -> list[Path]:
    return sorted(WORKFLOWS.glob("*.y*ml"))


@pytest.mark.parametrize("name", ["checks.yml"])
def test_check_workflows_run_on_every_pull_request_and_main_push(name: str) -> None:
    wf = workflow(name)
    on = triggers(wf)
    assert set(on) == {"pull_request", "push", "merge_group"}, name
    assert not on["pull_request"], f"{name}: a filtered pull_request trigger cannot be a required check"
    assert on["push"] == {"branches": ["main"]}, name
    assert on["merge_group"] == {"types": ["checks_requested"]}, f"{name}: the merge queue waits for its checks"
    for job_name, job in wf["jobs"].items():
        assert isinstance(job.get("timeout-minutes"), int), f"{name}:{job_name} has no timeout-minutes"



def go_modules() -> list[str]:
    return sorted(
        str(Path(p).parent)
        for p in tracked_files()
        if Path(p).name == "go.mod" and "vendor" not in Path(p).parts
    )


def test_unit_workflow_tests_every_go_module() -> None:
    modules = go_modules()
    assert modules, "no go.mod found; drop the go job or fix the search"
    job = workflow("checks.yml")["jobs"]["go"]
    assert sorted(job["strategy"]["matrix"]["module"]) == modules
    assert job["defaults"]["run"]["working-directory"] == "${{ matrix.module }}"

    setup = [s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/setup-go@")]
    assert len(setup) == 1
    assert re.fullmatch(r"actions/setup-go@[0-9a-f]{40}", setup[0]["uses"])
    assert setup[0]["with"]["go-version-file"] == "${{ matrix.module }}/go.mod"
    # setup-go reads the toolchain directive only when GOTOOLCHAIN is not local.
    assert setup[0]["env"]["GOTOOLCHAIN"] == "auto"
    assert job["env"]["GOTOOLCHAIN"] == "local"

    runs = "\n".join(s.get("run", "") for s in job["steps"])
    for command in ("gofmt -l", "go vet ./...", "go test -race ./..."):
        assert command in runs, command


def test_fuzz_smoke_stops_after_a_count_not_a_duration() -> None:
    runs = "\n".join(s.get("run", "") for s in workflow("checks.yml")["jobs"]["go"]["steps"])
    budgets = re.findall(r"-fuzztime=(\S+)", runs)
    assert budgets and len(budgets) == len(re.findall(r"-fuzz=\S+", runs))
    for budget in budgets:
        assert re.fullmatch(r"[1-9][0-9]*x", budget), budget


def test_pip_installs_only_the_pinned_requirements() -> None:
    installs = []
    for path in all_workflows():
        for line in path.read_text(encoding="utf-8").splitlines():
            if re.search(r"\bpip3? install\b", line):
                installs.append((path.name, line.strip()))
    assert installs, "no pip install found; drop this test or the requirements file"
    for name, line in installs:
        assert line == f"pip install -r {REQUIREMENTS}" or line == f"run: pip install -r {REQUIREMENTS}", (name, line)


def test_ci_requirements_are_exact_pins() -> None:
    lines = [
        line.strip()
        for line in (ROOT / REQUIREMENTS).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert {"pytest", "pyyaml"} <= {line.split("==")[0].lower() for line in lines}
    for line in lines:
        assert re.fullmatch(r"[A-Za-z0-9._-]+==[0-9][0-9A-Za-z.+!-]*", line), line


def test_python_version_and_tool_configs_declare_python_floor() -> None:
    version = (ROOT / ".python-version").read_text(encoding="utf-8").strip()
    assert version == "3.14", f"unexpected .python-version: {version}"

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject.get("project", {})
    assert project.get("requires-python") == ">=3.14"
    ruff = tomllib.loads((ROOT / "ruff.toml").read_text(encoding="utf-8"))
    assert ruff.get("target-version") == "py314"


def js_regex(pattern: str) -> re.Pattern[str]:
    """A Renovate (JavaScript) regex as a Python one: (?<name> -> (?P<name>."""
    if pattern.startswith("/") and pattern.endswith("/"):
        pattern = pattern[1:-1]
    return re.compile(re.sub(r"\(\?<(?=[A-Za-z])", "(?P<", pattern))


def regex_manager(dep_name: str) -> dict:
    managers = [m for m in RENOVATE["customManagers"] if m.get("depNameTemplate") == dep_name]
    assert len(managers) == 1, dep_name
    return managers[0]


def managed_files(manager: dict) -> list[str]:
    patterns = [js_regex(p) for p in manager["managerFilePatterns"]]
    return [p for p in tracked_files() if any(r.search(p) for r in patterns)]


def matches(manager: dict) -> list[tuple[str, re.Match[str]]]:
    found = []
    for path in managed_files(manager):
        text = (ROOT / path).read_text(encoding="utf-8")
        for pattern in manager["matchStrings"]:
            found += [(path, m) for m in js_regex(pattern).finditer(text)]
    return found


def test_renovate_tracks_every_just_pin() -> None:
    manager = regex_manager("just")
    assert manager["datasourceTemplate"] == "github-releases"
    assert manager["packageNameTemplate"] == "casey/just"

    pins = []
    for path in tracked_files():
        # A symlink (files/initrd/etc/resolv.conf) can point at a path that only exists at runtime.
        if path.startswith("docs/") or (ROOT / path).is_symlink():
            continue
        text = (ROOT / path).read_text(encoding="utf-8", errors="replace")
        pins += [(path, m.group(1)) for m in re.finditer(r"\bjust@([0-9][^\s'\"]*)", text)]
    found = [(path, m.group("currentValue")) for path, m in matches(manager)]

    assert len({p for p, _ in found}) >= 4, found
    assert sorted(found) == sorted(pins), "a just@ pin the Renovate manager does not match"
    assert len({v for _, v in found}) == 1, f"CI runs more than one just version: {found}"


def test_renovate_tracks_the_bst2_image_tag() -> None:
    manager = regex_manager("bst2")
    assert manager["datasourceTemplate"] == "git-refs"
    assert manager["currentValueTemplate"] == "master"
    assert manager["packageNameTemplate"].endswith("/freedesktop-sdk-docker-images.git")

    justfile = (ROOT / "Justfile").read_text(encoding="utf-8")
    image = re.search(r'^export bst2_image := env\("BST2_IMAGE", "([^"]+)"\)$', justfile, re.MULTILINE)
    assert image, "bst2_image moved; update the Renovate manager and this test"
    assert "@sha256:" not in image.group(1)

    found = matches(manager)
    assert [p for p, _ in found] == ["Justfile"]
    assert image.group(1).endswith(":" + found[0][1].group("currentDigest"))


def test_renovate_holds_bst2_bumps_for_a_human_to_confirm_the_tag() -> None:
    # git-refs reports a master commit before its image pipeline has published
    # the bst2 tag, so the bump must not automerge.
    # matchPackageNames compares against packageName, not depName, so the rule
    # must name the manager's packageNameTemplate or it never applies.
    manager = next(m for m in RENOVATE["customManagers"] if m.get("depNameTemplate") == "bst2")
    rules = [
        r
        for r in RENOVATE["packageRules"]
        if r.get("matchPackageNames") == [manager["packageNameTemplate"]] and "automerge" in r
    ]
    assert len(rules) == 1, rules
    rule = rules[0]
    assert rule.get("matchDatasources", [manager["datasourceTemplate"]]) == [manager["datasourceTemplate"]]
    assert rule["automerge"] is False
    assert any("skopeo inspect" in note for note in rule["prBodyNotes"])


def test_renovate_holds_freedesktop_sdk_bumps_for_review() -> None:
    # The junction is the whole base OS. git-refs has no release timestamps,
    # so minimumReleaseAge cannot gate it; the human review is the gate.
    rules = [
        r
        for r in RENOVATE["packageRules"]
        if r.get("matchPackageNames") == ["https://gitlab.com/freedesktop-sdk/freedesktop-sdk.git"]
    ]
    assert len(rules) == 1, rules
    assert rules[0]["automerge"] is False
    assert "minimumReleaseAge" not in rules[0]


def docker_manager() -> dict:
    managers = [
        m for m in RENOVATE["customManagers"]
        if m.get("datasourceTemplate") == "docker" and "/^Justfile$/" in m.get("managerFilePatterns", [])
    ]
    assert len(managers) == 1, managers
    return managers[0]


def test_renovate_tracks_every_justfile_tool_image_by_tag_and_digest() -> None:
    justfile = (ROOT / "Justfile").read_text(encoding="utf-8")
    images = dict(re.findall(r'^export ([a-z0-9_]+_image|check_image_base) := env\("[A-Z0-9_]+", "([^"]+)"\)$', justfile, re.M))
    assert set(images) == {"check_image_base", "oras_image", "bst2_image", "bats_image", "butane_image"}, images
    pinned = {name: ref for name, ref in images.items() if name != "bst2_image"}
    for name, ref in pinned.items():
        assert re.fullmatch(r"[a-z0-9./-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}", ref), f"{name} is not tag@sha256: {ref}"

    found = {
        f"{m['depName']}:{m['currentValue']}@{m['currentDigest']}"
        for path, m in matches(docker_manager())
        if path == "Justfile"
    }
    assert found == set(pinned.values()), "a Justfile tool image the docker manager does not match"


def test_renovate_tracks_the_hand_written_kubeflex_postgres_image() -> None:
    patterns = [js_regex(p) for p in RENOVATE["kubernetes"]["managerFilePatterns"]]
    managed = sorted(p for p in tracked_files() if any(r.search(p) for r in patterns))
    assert managed == [
        "files/homelab/addons/31-kubestellar-full/20-postgres.yaml",
        "files/homelab/manifests/63-bluefin-node-info/10-bluefin-node-info.yaml",
    ]

    pg_images = re.findall(r"^\s*image: (\S+)$", (ROOT / managed[0]).read_text(encoding="utf-8"), re.M)
    assert len(pg_images) == 1, pg_images
    pin = re.fullmatch(r"docker\.io/library/postgres:17\.([0-9]+)-alpine@sha256:[0-9a-f]{64}", pg_images[0])
    assert pin, pg_images[0]
    assert int(pin.group(1)) >= 12, "17.10 to 17.12 are security releases"

    node_info_images = re.findall(r"^\s*image: (\S+)$", (ROOT / managed[1]).read_text(encoding="utf-8"), re.M)
    assert len(node_info_images) == 1, node_info_images
    assert re.fullmatch(r"ghcr\.io/projectbluefin/lab-runner:\d+\.\d+@sha256:[0-9a-f]{64}", node_info_images[0])

    rules = [r for r in RENOVATE["packageRules"] if r.get("matchPackageNames") == ["docker.io/library/postgres"]]
    assert [r.get("matchManagers") for r in rules] == [["kubernetes"]] * len(rules)
    assert any(r.get("matchUpdateTypes") == ["major"] and r.get("enabled") is False for r in rules)
    assert any("matchUpdateTypes" not in r and r.get("automerge") is False for r in rules)


def test_renovate_tracks_oras_with_sync_pins() -> None:
    rules = [r for r in RENOVATE["packageRules"] if r.get("matchPackageNames") == ["ghcr.io/oras-project/oras"]]
    assert len(rules) == 1, rules
    rule = rules[0]
    assert rule["matchDatasources"] == ["docker"]
    assert rule["automerge"] is False
    assert rule["minimumReleaseAge"] == "5 days"
    task = rule["postUpgradeTasks"]
    assert task["commands"] == ["python3 .github/scripts/sync-pins.py --changed"]
    assert task["executionMode"] == "branch"
    assert ".github/workflows/*.yml" in task["fileFilters"]
    assert "Justfile" in task["fileFilters"]


def test_renovate_automerges_through_the_merge_queue() -> None:
    # The org-inherited Renovate config automerges with platformAutomerge
    # off, so Renovate would merge directly, which the merge queue refuses.
    # GitHub's auto-merge enqueues instead (docs/skills/merge-queue.md).
    assert RENOVATE["platformAutomerge"] is True
    assert RENOVATE["internalChecksFilter"] == "strict"


@pytest.fixture(scope="module")
def homelab_renderer():
    path = ROOT / "scripts" / "render-homelab-manifests.py"
    spec = importlib.util.spec_from_file_location("render_homelab_renovate", path)
    render = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = render
    spec.loader.exec_module(render)

    return render


def homelab_pins(render) -> list[tuple[str, str, str]]:
    """(datasource, package, version) of every component pin in the renderer."""
    pins = [("docker", "docker.io/grafana/grafana", render.GRAFANA_TAG)]
    for component in render.COMPONENTS + render.ADDON_COMPONENTS:
        source = component.source
        if isinstance(source, render.Manifest):
            url = re.fullmatch(
                r"https://(?:raw\.githubusercontent\.com/([^/]+/[^/]+)/(v[^/]+)"
                r"|github\.com/([^/]+/[^/]+)/releases/download/(v[^/]+))/.+",
                source.url,
            )
            assert url, f"{component.directory}: no Renovate manager understands {source.url}"
            repo, version = (g for g in url.groups() if g)
            pins.append(("github-releases", repo, version))
        elif source.repo.startswith("oci://"):
            pins.append(("docker", f"{source.repo.removeprefix('oci://')}/{source.name}", source.version))
        else:
            pins.append(("helm", f"{source.repo} {source.name}", source.version))
    return pins


def homelab_managers() -> list[dict]:
    return [m for m in RENOVATE["customManagers"] if m.get("depTypeTemplate") == "homelab-component"]


def test_renovate_tracks_every_homelab_component_pin(homelab_renderer) -> None:
    found = []
    for manager in homelab_managers():
        datasource = manager["datasourceTemplate"]
        for _, m in matches(manager):
            groups = m.groupdict()
            if "depNameTemplate" in manager:
                package = manager["depNameTemplate"]
            elif datasource == "docker":
                assert manager["packageNameTemplate"] == "{{{ociRepository}}}/{{{depName}}}"
                package = f"{groups['ociRepository']}/{groups['depName']}"
            elif datasource == "helm":
                package = f"{groups['registryUrl']} {groups['depName']}"
            else:
                package = groups["depName"]
            found.append((datasource, package, groups["currentValue"]))

    assert sorted(found) == sorted(homelab_pins(homelab_renderer))


def test_renovate_groups_homelab_pins_for_review() -> None:
    # A version bump alone is not mergeable: the SHA-256 and the rendered YAML
    # change with it. Isolate them in homelab-manifests so they never block
    # weekly-automerge or weekly-review.
    rule = RENOVATE["packageRules"][-1]
    assert rule["matchDepTypes"] == ["homelab-component"]
    assert "dependencyDashboardApproval" not in rule
    assert rule["groupName"] == "homelab-manifests"
    assert rule["groupSlug"] == "homelab-manifests"
    # OCI releases carry no date, which a cooldown would hold forever.
    assert rule["minimumReleaseAge"] is None
    assert rule["pinDigests"] is False
    assert rule["automerge"] is False
    assert "--print-pins" in rule["prBodyNotes"][0]
    assert "just render-homelab-manifests" in rule["prBodyNotes"][0]
    notes = "\n".join(rule["prBodyNotes"])
    assert "ENVOY_PROXY_IMAGE" in notes and "ENVOY_PROXY_FOR_GATEWAY" in notes
    tool_rule = next(r for r in RENOVATE["packageRules"]
                     if "scripts/render-homelab-manifests.py" in r.get("matchFileNames", []))
    tool_manager = next(m for m in RENOVATE["customManagers"] if "HELM|SKOPEO" in m["matchStrings"][0])
    assert tool_rule["matchDepTypes"] == [tool_manager["depTypeTemplate"]] == ["homelab-renderer-tool"]


def test_rendered_homelab_manifests_match_pins(homelab_renderer) -> None:
    render = homelab_renderer
    for component in render.COMPONENTS + render.ADDON_COMPONENTS:
        expected = render.GENERATED + render.source_header(component.source)
        with component.manifest_path.open(encoding="utf-8") as manifest:
            assert manifest.read(len(expected)) == expected, (
                f"{component.directory}: source pin changed, run just render-homelab-manifests"
            )


def test_every_renovate_custom_manager_matches_live_files() -> None:
    seen: dict[tuple[str, int], str] = {}
    for idx, manager in enumerate(RENOVATE["customManagers"]):
        found = matches(manager)
        assert found, f"customManager matches no live files: {manager.get('description', manager['matchStrings'])}"
        for path, m in found:
            text = (ROOT / path).read_text(encoding="utf-8")
            line_no = text.count("\n", 0, m.start()) + 1
            key = (path, line_no)
            assert key not in seen, f"{path}:{line_no} matched by multiple customManagers ({seen[key]} and #{idx})"
            seen[key] = f"#{idx}"

    # Verify specific fixes from review.
    fsdk_matches = [m for m in RENOVATE["customManagers"] if "/^elements/freedesktop-sdk\\.bst$/" in m["managerFilePatterns"]]
    assert len(fsdk_matches) == 1
    found_fsdk = matches(fsdk_matches[0])
    assert len(found_fsdk) == 1 and found_fsdk[0][1].group("currentValue") == "freedesktop-sdk-26.08.6"

    pypi_mgr = next(m for m in RENOVATE["customManagers"] if m.get("datasourceTemplate") == "pypi")
    assert {p for p, _ in matches(pypi_mgr)} == {
        "elements/plugins/buildstream-plugins.bst",
        "elements/plugins/buildstream-plugins-community.bst",
    }

    pause_mgr = next(m for m in RENOVATE["customManagers"] if "/^include/kubeadm\\.yml$/" in m["managerFilePatterns"])
    pause_found = matches(pause_mgr)
    assert {p for p, _ in pause_found} == {"include/kubeadm.yml", "files/kubeadm/sysext/config.toml"}
    kubeadm_text = (ROOT / "include" / "kubeadm.yml").read_text(encoding="utf-8")
    pause_tag = re.search(r'pause-image:\s*"registry\.k8s\.io/pause:([^"]+)"', kubeadm_text)
    assert pause_tag is not None
    for _, m in pause_found:
        assert m.group("depName") == "registry.k8s.io/pause"
        assert m.group("currentValue") == pause_tag.group(1)

    nvidia_text = (ROOT / "include" / "nvidia.yml").read_text(encoding="utf-8")
    ev = re.search(r"nvidia-open-595 extractVersion=(\S+)", nvidia_text)
    assert ev is not None
    ev_re = js_regex(ev.group(1))
    assert ev_re.search("595.45.04/") and ev_re.search("595.80/")


def test_renovate_cooldown_is_scoped_and_never_global() -> None:
    # Global minimumReleaseAge would freeze git-refs/git-tags/HTML datasources.
    # Enabled updates are split into two weekly Tuesday post-release PRs:
    # weekly-automerge (safe updates, automerge: true) and weekly-review
    # (owner-gated / major updates, automerge: false).
    assert "config:best-practices" in RENOVATE["extends"]
    assert "gomodTidy" in RENOVATE["postUpdateOptions"]
    assert "minimumReleaseAge" not in RENOVATE
    assert "automergeSchedule" not in RENOVATE
    assert "separateMajorMinor" not in RENOVATE
    assert RENOVATE["timezone"] == "UTC"
    schedule = ["after 2pm and before 6pm on tuesday"]
    assert RENOVATE["schedule"] == schedule
    assert "updateNotScheduled" not in RENOVATE
    assert RENOVATE["groupName"] == "weekly-review"
    assert RENOVATE["groupSlug"] == "weekly-review"
    assert RENOVATE["separateMultipleMajor"] is False
    assert RENOVATE["separateMultipleMinor"] is False
    assert RENOVATE["dependencyDashboard"] == {
        "enabled": True,
        "pinned": True,
        "osvVulnerabilitySummary": "unresolved",
    }

    patch_pinned_pkgs = [
        "kubernetes/kubernetes",
        "kubernetes-sigs/cri-tools",
        "containerd/containerd",
        "opencontainers/runc",
        "containernetworking/plugins",
        "k0sproject/k0s",
        "linux-lts",
    ]
    split_rule = next(r for r in RENOVATE["packageRules"] if r.get("separateMinorPatch") is True)
    assert split_rule["matchPackageNames"] == patch_pinned_pkgs
    assert "matchUpdateTypes" not in split_rule

    linux_idx, linux_rule = next(
        (i, r) for i, r in enumerate(RENOVATE["packageRules"])
        if r.get("matchPackageNames") == ["linux-lts"] and r.get("automerge") is True
    )
    minor_idx, k8s_minor_rule = next(
        (i, r) for i, r in enumerate(RENOVATE["packageRules"])
        if r.get("matchPackageNames") == patch_pinned_pkgs and r.get("matchUpdateTypes") == ["major", "minor"]
    )
    assert linux_idx < minor_idx
    assert k8s_minor_rule.get("enabled", True) is True
    assert k8s_minor_rule["automerge"] is False
    assert k8s_minor_rule["groupName"] == "weekly-review"
    assert k8s_minor_rule["groupSlug"] == "weekly-review"
    assert linux_rule["minimumReleaseAge"] == "5 days"

    gomod_indirect = next(
        r for r in RENOVATE["packageRules"]
        if r.get("matchManagers") == ["gomod"] and r.get("matchDepTypes") == ["indirect"]
    )
    assert gomod_indirect["enabled"] is True

    tailscale_rule = next(
        r for r in RENOVATE["packageRules"]
        if r.get("matchPackageNames") == ["tailscale"]
    )
    assert tailscale_rule["matchDatasources"] == ["custom.tailscale-stable"]
    assert tailscale_rule["automerge"] is True
    assert tailscale_rule["groupName"] == "weekly-automerge"
    assert "minimumReleaseAge" not in tailscale_rule

    timestampless = {"git-refs", "git-tags", "custom.nvidia-driver", "custom.kernel-nfs-utils", "custom.sourceforge-files", "custom.tailscale-stable"}
    timestampless_pkgs = {"nvidia-open-595", "nvidia-open-620", "nfs-utils", "rpcbind", "gptfdisk", "tailscale"}
    for rule in RENOVATE["packageRules"]:
        assert "schedule" not in rule, f"per-rule schedule splits the weekly batch: {rule}"
        assert rule.get("groupName") in {None, "weekly-automerge", "weekly-review", "homelab-manifests"}, f"unexpected groupName: {rule}"
        if rule.get("automerge") is True:
            assert rule["groupName"] == "weekly-automerge", f"automerge rule not in weekly-automerge: {rule}"
            assert rule["groupSlug"] == "weekly-automerge", f"automerge rule missing groupSlug: {rule}"
        if rule.get("automerge") is False and rule.get("matchDepTypes") != ["homelab-component"]:
            assert rule["groupName"] == "weekly-review", f"non-automerge rule not in weekly-review: {rule}"
            assert rule["groupSlug"] == "weekly-review", f"non-automerge rule missing groupSlug: {rule}"
        if "minimumReleaseAge" not in rule:
            continue
        bad_ds = set(rule.get("matchDatasources", [])) & timestampless
        assert not bad_ds, f"minimumReleaseAge paired with timestampless datasource {bad_ds}: {rule}"
        bad_pkgs = set(rule.get("matchPackageNames", [])) & timestampless_pkgs
        assert not bad_pkgs, f"minimumReleaseAge paired with timestampless package {bad_pkgs}: {rule}"

    # Only the homelab report-only rule may follow it: it has to override the
    # catchall's group, so majors are not regrouped into weekly-review.
    major_catchall = RENOVATE["packageRules"][-2]
    assert major_catchall["matchUpdateTypes"] == ["major"]
    assert major_catchall["automerge"] is False
    assert major_catchall["groupName"] == "weekly-review"
    assert major_catchall["groupSlug"] == "weekly-review"

    by_manager = {
        tuple(r["matchManagers"]): r
        for r in RENOVATE["packageRules"]
        if "matchManagers" in r
    }
    assert by_manager[("github-actions",)]["minimumReleaseAge"] == "5 days"
    assert by_manager[("github-actions",)]["automerge"] is False
    assert by_manager[("pip_requirements",)]["minimumReleaseAge"] == "5 days"
    assert by_manager[("pip_requirements",)]["automerge"] is True

    just_rules = [r for r in RENOVATE["packageRules"] if r.get("matchPackageNames") == ["casey/just"]]
    assert len(just_rules) == 1
    assert just_rules[0]["minimumReleaseAge"] == "5 days"
    assert just_rules[0]["automerge"] is False

    docker_ci = [
        r for r in RENOVATE["packageRules"]
        if r.get("matchDatasources") == ["docker"] and r.get("matchFileNames") == ["Justfile"]
    ]
    assert len(docker_ci) == 1
    assert docker_ci[0]["minimumReleaseAge"] == "5 days"
    assert docker_ci[0]["automerge"] is True

    upstream = next(
        r for r in RENOVATE["packageRules"]
        if r.get("matchDatasources") == ["github-releases", "docker", "pypi", "custom.kernel-org"]
    )
    assert upstream["minimumReleaseAge"] == "5 days"
    assert upstream["automerge"] is True

    for pkg in ("linux-lts", "Homebrew/brew"):
        rule = next(r for r in RENOVATE["packageRules"] if r.get("matchPackageNames") == [pkg])
        assert rule["minimumReleaseAge"] == "5 days"
        assert rule["automerge"] is True

    pause_rule = next(r for r in RENOVATE["packageRules"] if r.get("matchPackageNames") == ["registry.k8s.io/pause"])
    assert pause_rule["pinDigests"] is False
    assert pause_rule["minimumReleaseAge"] == "5 days"
    assert pause_rule["automerge"] is False

    vendored_rule = next(
        r for r in RENOVATE["packageRules"]
        if r.get("matchPackageNames") == ["ROCm/container-toolkit", "Umio-Yasuno/amdgpu_top"]
    )
    assert vendored_rule["minimumReleaseAge"] == "5 days"
    assert vendored_rule["automerge"] is False

    pg_rule = next(
        r for r in RENOVATE["packageRules"]
        if r.get("matchPackageNames") == ["docker.io/library/postgres"] and "automerge" in r
    )
    assert pg_rule["minimumReleaseAge"] == "5 days"
    assert pg_rule["automerge"] is False

    assert by_manager[("gomod", "pre-commit")]["minimumReleaseAge"] == "5 days"
    assert by_manager[("gomod", "pre-commit")]["automerge"] is True


def test_renovate_tracks_the_ci_requirements() -> None:
    # Renovate's default pip_requirements file pattern.
    default = re.compile(r"(^|/)[\w-]*requirements([-._]\w+)?\.(txt|pip)$")
    assert default.search(REQUIREMENTS)
    assert RENOVATE.get("pip_requirements", {}).get("enabled", True)



def test_linters_run_from_images_pinned_by_digest() -> None:
    steps = [s for job in workflow("checks.yml")["jobs"].values() for s in job["steps"]]
    images = [s["uses"] for s in steps if s.get("uses", "").startswith("docker://")]
    assert {re.sub(r"[:@].*", "", i.rsplit("/", 1)[-1]) for i in images} == {"actionlint", "zizmor"}
    for image in images:
        assert re.search(r":[0-9][^@]*@sha256:[0-9a-f]{64}$", image), image


def test_actionlint_knows_every_runner_label() -> None:
    config = yaml.safe_load((ROOT / ".github" / "actionlint.yaml").read_text(encoding="utf-8"))
    labels = set(config["self-hosted-runner"]["labels"])
    used = {job["runs-on"] for path in all_workflows() for job in yaml.safe_load(path.read_text())["jobs"].values() if "runs-on" in job}
    assert "ubuntu-26.04" in used and "ubuntu-26.04" in labels


STATUS_JOB = workflow("build-aarch64.yml")["jobs"]["status"]
STATUS_JOBS = {
    "build.yml": ("status", "${{ !cancelled() && github.event_name == 'push' }}"),
    "build-aarch64.yml": ("status", "${{ !cancelled() && github.event_name == 'schedule' }}"),
    "promote-stable.yml": ("status", "${{ !cancelled() && (github.event_name == 'schedule' || needs.select.outputs.forced == 'true') }}"),
}


@pytest.mark.parametrize("name", sorted(STATUS_JOBS))
def test_status_jobs_hold_issues_write_only_and_run_the_shared_script(name: str) -> None:
    wf = workflow(name)
    job_name, cond = STATUS_JOBS[name]
    job = wf["jobs"][job_name]
    assert job["if"] == cond
    assert job["permissions"] == {"issues": "write"}
    # build.yml's boot-test matrix reports through boot-test-result.
    via_gate = {"boot-test"} if name == "build.yml" else set()
    assert set(job["needs"]) == set(wf["jobs"]) - {job_name} - via_gate, "every other job reports"
    if name == "promote-stable.yml":
        checkout = job["steps"][0]
        report = next(s for s in job["steps"] if s.get("name") == "Open, update or close the tracking issue")
    else:
        checkout, report = job["steps"]
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"]["sparse-checkout"] == ".github/scripts/tracking-issue.sh"
    assert report["run"].startswith("bash .github/scripts/tracking-issue.sh ")
    assert "${{" not in report["run"], "context goes through env:, not inline"
    if name in ("promote-stable.yml", "build-aarch64.yml", "build.yml"):
        # A scenario that hits its job's timeout-minutes is reported as
        # cancelled, which is a failure the weekly run must report.
        assert report["env"]["FAILED"] == "${{ contains(needs.*.result, 'failure') || contains(needs.*.result, 'cancelled') }}"
    else:
        assert report["env"]["FAILED"] == "${{ contains(needs.*.result, 'failure') }}"


FAKE_GH = """#!/usr/bin/env bash
args="$*"
printf '%s\\n' "${args//$'\\n'/ }" >> "${GH_LOG}"
if [ "$1 $2" = "issue list" ]; then
  printf '%s' "${GH_OPEN_ISSUE}"
fi
"""


@pytest.mark.parametrize(
    ("failed", "open_issue", "expected"),
    [
        ("true", "", "issue create --title Weekly aarch64 build failing"),
        ("true", "42", "issue comment 42 --body Failed again: https://run"),
        ("false", "42", "issue close 42 --comment The weekly aarch64 release build passes again: https://run"),
        ("false", "", None),
    ],
)
def test_status_script(tmp_path: Path, failed: str, open_issue: str, expected: str | None) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    log = tmp_path / "gh.log"
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "GH_LOG": str(log),
        "GH_OPEN_ISSUE": open_issue,
        "FAILED": failed,
        "RUN_URL": "https://run",
    }
    subprocess.run(["bash", "-c", STATUS_JOB["steps"][1]["run"]], env=env, check=True, cwd=ROOT)
    calls = log.read_text().splitlines()
    assert calls[0].startswith("issue list --state open")
    if expected is None:
        assert calls[1:] == []
    else:
        assert len(calls) == 2 and calls[1].startswith(expected), calls


FAKE_GH_JQ = """#!/usr/bin/env bash
args="$*"
printf '%s\\n' "${args//$'\\n'/ }" >> "${GH_LOG}"
if [ "$1 $2" = "issue list" ]; then
  jq_expr=""
  while [ $# -gt 0 ]; do
    if [ "$1" = "--jq" ]; then
      jq_expr="$2"
      shift 2
      continue
    fi
    shift
  done
  jq -r "${jq_expr}" <<<"${GH_ISSUES_JSON}"
fi
"""


@pytest.mark.parametrize(
    ("failed", "issues", "expected"),
    [
        # A squatted user-authored or null-authored issue must not prevent opening the bot's own issue.
        (
            "true",
            [
                {"number": 10, "title": "Weekly aarch64 build failing", "author": {"login": "someone"}},
                {"number": 11, "title": "Weekly aarch64 build failing", "author": None},
            ],
            "issue create --title Weekly aarch64 build failing",
        ),
        # A passing run must not close a user-authored issue with the same title.
        (
            "false",
            [{"number": 10, "title": "Weekly aarch64 build failing", "author": {"login": "someone"}}],
            None,
        ),
        # When both a squatted user issue and a bot-authored issue are open, comment on the bot's issue.
        (
            "true",
            [
                {"number": 10, "title": "Weekly aarch64 build failing", "author": {"login": "someone"}},
                {"number": 42, "title": "Weekly aarch64 build failing", "author": {"login": "app/github-actions"}},
            ],
            "issue comment 42 --body Failed again: https://run",
        ),
        # On recovery, close only the bot-authored issue.
        (
            "false",
            [
                {"number": 10, "title": "Weekly aarch64 build failing", "author": {"login": "someone"}},
                {"number": 42, "title": "Weekly aarch64 build failing", "author": {"login": "app/github-actions"}},
            ],
            "issue close 42 --comment The weekly aarch64 release build passes again: https://run",
        ),
    ],
)
def test_tracking_issue_ignores_non_bot_authors(
    tmp_path: Path, failed: str, issues: list[dict[str, object]], expected: str | None
) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(FAKE_GH_JQ)
    gh.chmod(0o755)
    log = tmp_path / "gh.log"
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "GH_LOG": str(log),
        "GH_ISSUES_JSON": json.dumps(issues),
        "FAILED": failed,
        "RUN_URL": "https://run",
    }
    subprocess.run(["bash", "-c", STATUS_JOB["steps"][1]["run"]], env=env, check=True, cwd=ROOT)
    calls = log.read_text().splitlines()
    assert "--json number,title,author" in calls[0], calls[0]
    if expected is None:
        assert calls[1:] == [], calls
    else:
        assert len(calls) == 2 and calls[1].startswith(expected), calls


def test_prow_token_reaches_only_the_prow_job() -> None:
    # PROW_TOKEN is the one repository secret outside a main-only environment
    # (docs/skills/merge-queue.md): only the prow job, which runs no
    # repository code, may name it.
    readers = [
        (path.name, name)
        for path in all_workflows()
        for name, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items()
        if "PROW_TOKEN" in json.dumps(job)
    ]
    assert readers == [("prow.yml", "prow")]
    job = workflow("prow.yml")["jobs"]["prow"]
    assert job["secrets"] == {"token": "${{ secrets.PROW_TOKEN }}"}
    assert re.fullmatch(r"cncf/prow-github-actions/\.github/workflows/prow\.yml@[0-9a-f]{40}", job["uses"])
    assert "steps" not in job


def test_prow_schedule_splits_reconciliation_and_label_sync() -> None:
    wf = workflow("prow.yml")
    crons = [entry["cron"] for entry in triggers(wf)["schedule"]]
    assert crons == ["23 */4 * * *", "23 3 * * 0"]

    assert wf["concurrency"]["cancel-in-progress"] is False
    assert "github.event_name == 'schedule'" in wf["concurrency"]["group"]

    prow = wf["jobs"]["prow"]
    assert f"github.event.schedule == '{crons[0]}'" in prow["if"]
    assert prow["with"]["jobs"] == "${{ github.event_name == 'schedule' && 'sweep lgtm' || 'lgtm' }}"

    label_sync = wf["jobs"]["label-sync"]
    assert f"github.event.schedule == '{crons[1]}'" in label_sync["if"]
    assert label_sync["with"]["jobs"] == "label-sync"


@pytest.mark.parametrize("path", ["docs/skills/ci-tooling.md", "docs/skills/index.md", "AGENTS.md", "README.md", "CONTRIBUTING.md"])
def test_pre_commit_docs_checks_run_on_every_doc(path: str) -> None:
    # pre-commit matches `files` against each changed path with re.search, so
    # a bare `docs/` followed by `)$` would only match the directory itself.
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    hook = next(h for repo in config["repos"] for h in repo["hooks"] if h["id"] == "docs-checks")
    assert re.search(hook["files"], path)
