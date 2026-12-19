"""Exercise release metadata offline without publishing or querying GitHub."""
from pathlib import Path

import pytest


@pytest.fixture
def release(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    import release_notes
    return release_notes


def test_release_matches_extension_and_changelog(release):
    tag, changes = release.metadata()
    text = release.notes(tag, changes)
    assert changes in text
    for suffix in ("chrome.zip", "source.zip", "windows-x64.msi", "windows-x64-portable.zip"):
        assert f"PaperWeave-{tag[1:]}-{suffix}" in text
    assert "SHA256SUMS.txt" in text and f"/blob/{tag}/docs/installation.md" in text


def test_release_requires_new_version_and_matching_ref(release):
    previous = [{"tagName": "v1.9.0", "isDraft": False}]
    assert release.should_publish("v1.10.0", previous, "refs/heads/main")
    assert release.should_publish("v1.10.0", previous, "refs/tags/v1.10.0")
    assert not release.should_publish("v1.9.0", previous, "refs/heads/main")
    assert not release.should_publish("v1.10.0", [{"tagName": "v1.10.0", "isDraft": True}], "refs/heads/main")
    for ref in ("refs/heads/feature", "refs/tags/v1.10.1", "refs/pull/1/merge"):
        with pytest.raises(ValueError):
            release.should_publish("v1.10.0", previous, ref)
    with pytest.raises(ValueError):
        release.should_publish("v1.8.0", previous, "refs/heads/main")
