"""Guard against Docker interpreting the website's CSS as Dockerfile LABEL."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import subprocess

import pytest

spec = spec_from_file_location("review", Path(__file__).resolve().parents[1] / "scripts/playground_r4.py")
review = module_from_spec(spec)
spec.loader.exec_module(review)


@pytest.mark.parametrize("fail_build", [False, True])
def test_separate_context_and_cleanup(tmp_path, monkeypatch, fail_build):
    package = Path("src/liquid_personalization_app")
    relative = package / "templates/index.html"
    page = tmp_path / relative
    page.parent.mkdir(parents=True)
    page.write_text("<style>label { display: block; }</style>")
    (tmp_path / package / "r4_review.py").write_text("# test")
    (tmp_path / package / ".env").write_text("excluded")
    monkeypatch.setattr(review, "ROOT", tmp_path)
    contexts = []

    def fake_cli(argv, *, input):
        assert argv[:-1] == ["docker", "build", "--network=none", "--pull=false", "-t", review.IMAGE]
        assert input is None
        context = Path(argv[-1])
        contexts.append(context)
        assert context.is_dir()
        assert (context / "Dockerfile").read_text().splitlines() == [
            "FROM liquid-personalization-app:monitoring-v1",
            "COPY src/ /opt/review/",
            "ENV PYTHONPATH=/opt/review",
        ]
        assert (context / relative).read_bytes() == page.read_bytes()
        assert (context / package / "r4_review.py").is_file()
        assert not (context / package / ".env").exists()
        if fail_build:
            raise subprocess.CalledProcessError(1, argv)
        return b""

    monkeypatch.setattr(subprocess, "check_output", fake_cli)
    if fail_build:
        with pytest.raises(subprocess.CalledProcessError):
            review.build_review(review.APP + ":monitoring-v1")
    else:
        review.build_review(review.APP + ":monitoring-v1")
    assert len(contexts) == 1 and not contexts[0].exists()
