"""发布流水线的安全边界：只从标签构建、必须签名、最小权限、依赖冻结。"""

from __future__ import annotations

from importlib import metadata
from pathlib import Path
import re

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
LOCK = (ROOT / "requirements-release.txt").read_text(encoding="utf-8")


def test_release_runs_only_for_version_tags_with_concurrency_guard():
    assert "workflow_dispatch" not in WORKFLOW
    assert '      - "v*"' in WORKFLOW
    assert "permissions:\n  contents: read" in WORKFLOW
    assert "cancel-in-progress: false" in WORKFLOW
    assert "persist-credentials: false" in WORKFLOW


def test_every_action_is_pinned_to_a_full_commit_sha():
    uses = re.findall(r"uses:\s*([^\s#]+)", WORKFLOW)
    assert len(uses) >= 5
    for action in uses:
        assert re.fullmatch(r"[A-Za-z0-9.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}", action), action


def test_build_is_read_only_and_only_the_separate_publish_job_can_write():
    build, publish = WORKFLOW.split("\n  publish:\n", 1)
    assert "permissions:\n      contents: read" in build
    assert "permissions:\n      contents: write" not in build
    assert "permissions:\n      contents: write" in publish
    assert publish.count("contents: write") == 1
    assert "needs: build" in publish
    assert "if: startsWith(github.ref, 'refs/tags/v')" in publish


def test_release_cannot_be_built_without_both_real_signatures():
    assert "HUANGLATIN_UPDATE_SIGNING_KEY" in WORKFLOW
    assert "--require-sign --require-update-signing" in WORKFLOW
    assert "--skip-sign" not in WORKFLOW
    assert WORKFLOW.count("未配置 HUANGLATIN_SIGN_CERT_BASE64") == 1
    assert "拒绝生成未签名正式版本" in WORKFLOW
    assert "Get-AuthenticodeSignature" in WORKFLOW
    assert 'if ($sig.Status -ne "Valid")' in WORKFLOW
    assert "tools/verify_update_manifest.py" in WORKFLOW
    assert "tools/smoke_release.py" in WORKFLOW


def test_publish_waits_for_verified_build_and_verifies_existing_tag():
    build, publish = WORKFLOW.split("\n  publish:\n", 1)
    assert "smoke_release.py" in build and "smoke_release.py" not in publish
    assert "needs: build" in publish
    assert "gh release create" in publish
    assert "--verify-tag" in publish
    assert "softprops/action-gh-release" not in WORKFLOW
    assert "failure()" in build and "release-failure-diagnostics" in build


def test_release_dependencies_are_fully_locked_and_match_verified_environment():
    first_content_line = next(line for line in LOCK.splitlines() if line.strip() and not line.startswith("#"))
    assert "==" in first_content_line
    for raw in LOCK.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        requirement = Requirement(line)
        # 发布环境按固定版本安装；同时核对锁定文件确实对应当前完整测试通过的虚拟环境。
        assert "==" in line and not requirement.extras
        installed = metadata.version(requirement.name)
        assert requirement.specifier.contains(installed, prereleases=True), (
            requirement.name,
            installed,
            line,
        )
    assert canonicalize_name("PySide6_Essentials") in {
        canonicalize_name(Requirement(line.strip()).name)
        for line in LOCK.splitlines()
        if line.strip() and not line.startswith("#")
    }
    assert "requirements-release.txt" in WORKFLOW
    assert "requirements-dev.txt" not in WORKFLOW and "requirements-build.txt" not in WORKFLOW
    assert "pip install --upgrade" not in WORKFLOW
