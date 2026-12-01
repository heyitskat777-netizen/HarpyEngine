"""Exercise the Windows staging boundary without a real credential."""

import subprocess

import pytest
import stage_verified_main as stage


def test_keeps_credentials_off_command_line_and_redirect(monkeypatch, tmp_path):
    secret = "example-fixture-credential"
    git = tmp_path / "git.exe"
    url = stage.PREFIX + "actions/artifacts/123/zip"

    def fill(args, **kwargs):
        assert args == [str(git), "credential", "fill"]
        assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
        assert kwargs["env"]["GCM_INTERACTIVE"] == "Never"
        return subprocess.CompletedProcess(args, 0, f"password={secret}\n".encode())

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self):
            return b"ok"

    def open_request(request, **_):
        assert request.unredirected_hdrs["Authorization"] == f"Bearer {secret}"
        assert "Authorization" not in request.headers
        return Response()

    monkeypatch.setattr(stage.subprocess, "run", fill)
    monkeypatch.setattr(stage, "urlopen", open_request)
    assert stage.github(url, git=git) == b"ok"
    with pytest.raises(ValueError, match="Unexpected"):
        stage.github("repos/another/repo/actions/artifacts/123/zip", git=git)


def test_missing_cached_sign_in_waits_without_prompting(monkeypatch, tmp_path):
    monkeypatch.setattr(
        stage.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, b"")
    )
    with pytest.raises(stage.ArtifactAccessPending):
        stage.windows_credential(tmp_path / "git.exe")
