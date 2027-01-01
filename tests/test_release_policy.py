"""发布流水线的安全边界：签名优先、应急签名缺失必须显式披露、最小权限。"""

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
    assert "workflow_dispatch:" in WORKFLOW
    assert "allow_unsigned:" in WORKFLOW and "default: false" in WORKFLOW
    assert "手动触发并显式勾选 allow_unsigned=true" in WORKFLOW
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


def test_release_requires_real_signatures_unless_maintainer_explicitly_allows_unsigned():
    assert "HUANGLATIN_UPDATE_SIGNING_KEY" in WORKFLOW
    assert "--require-sign --require-update-signing" in WORKFLOW
    # 只允许工作流内唯一的应急分支使用 skip-sign，且仍强制更新清单签名。
    assert WORKFLOW.count("--skip-sign") == 1
    assert "--skip-sign --require-update-signing" in WORKFLOW
    assert 'if ("${{ inputs.allow_unsigned }}" -ne "true")' in WORKFLOW
    assert 'if ($env:HUANGLATIN_UNSIGNED_RELEASE -eq "1")' in WORKFLOW
    assert WORKFLOW.count("未配置 HUANGLATIN_SIGN_CERT_BASE64") == 1
    assert "拒绝生成未签名正式版本" in WORKFLOW
    assert "Get-AuthenticodeSignature" in WORKFLOW
    assert 'if ($sig.Status -ne "Valid")' in WORKFLOW
    assert "不声称它们已签名" in WORKFLOW
    assert "UNSIGNED_RELEASE: ${{ needs.build.outputs.unsigned }}" in WORKFLOW
    assert "未做 Authenticode 数字签名" in WORKFLOW
    assert "--notes-file \"$notes_file\"" in WORKFLOW
    assert "tools/verify_update_manifest.py" in WORKFLOW
    assert "tools/smoke_release.py" in WORKFLOW
    assert "Get-FileHash -Algorithm SHA256" in WORKFLOW
    assert "HuangLatinToolbox\\.exe$" in WORKFLOW


def test_checksum_manifest_covers_both_released_executable_names():
    builder = (ROOT / "tools" / "build_release.py").read_text(encoding="utf-8")
    assert "checksums = write_checksums(outputs + [update_asset])" in builder


def test_publish_waits_for_verified_build_and_verifies_existing_tag():
    build, publish = WORKFLOW.split("\n  publish:\n", 1)
    assert "smoke_release.py" in build and "smoke_release.py" not in publish
    assert "needs: build" in publish
    assert "gh release create" in publish
    assert "--verify-tag" in publish
    assert "softprops/action-gh-release" not in WORKFLOW
    assert "failure()" in build and "release-failure-diagnostics" in build


def test_publish_embeds_the_verified_signed_manifest_in_release_body():
    """网络访问 Release 资产受限时，客户端可经 API 正文取回同一份已签清单。"""
    _, publish = WORKFLOW.split("\n  publish:\n", 1)
    assert "<!-- HUANGLATIN_UPDATE_MANIFEST_BASE64_START -->" in publish
    assert "<!-- HUANGLATIN_UPDATE_MANIFEST_BASE64_END -->" in publish
    assert "base64.b64encode(Path(sys.argv[2]).read_bytes())" in publish
    assert '"$notes_file" "release-files/update-manifest.json"' in publish
    assert 'cat docs/release-notes.md >> "$notes_file"' in publish
    assert publish.index("HUANGLATIN_UPDATE_MANIFEST_BASE64_START") < publish.index(
        "gh release create"
    )
    # 嵌入的只能是构建阶段已验签、哈希一致的下载资产对应清单，而非 API 的未签资料。
    build, _ = WORKFLOW.split("\n  publish:\n", 1)
    assert "python tools/verify_update_manifest.py --manifest dist/update-manifest.json" in build
    assert "release-files/update-manifest.json" in publish
    assert "notes_file=\"$RUNNER_TEMP/release-notes-final.md\"" in publish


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
