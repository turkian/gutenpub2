"""Settings loaded from .env."""

from gutenpub.env import load_env


def test_load_env(tmp_path, monkeypatch):
    for key in ("GP_A", "GP_B", "GP_C", "GP_EMPTY", "GP_SET"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GP_SET", "real")
    env = tmp_path / ".env"
    env.write_text(
        "# comment\nGP_A=1\nexport GP_B=\"two words\"\nGP_C='x=y'\nGP_EMPTY=\nGP_SET=file\nnoise\n"
    )
    assert load_env(env) == ["GP_A", "GP_B", "GP_C"]
    import os

    assert (os.environ["GP_A"], os.environ["GP_B"], os.environ["GP_C"]) == ("1", "two words", "x=y")
    assert "GP_EMPTY" not in os.environ and os.environ["GP_SET"] == "real"
    assert load_env(tmp_path / "missing") == []
