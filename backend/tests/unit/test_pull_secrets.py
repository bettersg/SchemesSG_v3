import io
import json
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from dotenv import dotenv_values


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import pull_secrets as ps  # noqa: E402
from app_config import FRONTEND_REQUIRED, FUNCTIONS_REQUIRED, PROCESSOR_ONLY, URL_KEYS, parse_app_config  # noqa: E402


def test_replaces_secret_lines_and_keeps_everything_else():
    text = (
        "# Azure\n"
        "AZURE_OPENAI_ENDPOINT_SEA = https://sea.example\n"
        "AZURE_OPENAI_API_KEY_SEA = stale\n"
        "export SLACK_BOT_TOKEN=old\n"
        "\n"
        "SLACK_CHANNEL_ID=C1\n"
        "SLACK_BOT_TOKEN=duplicate\n"
    )
    out = ps.merge(text, {"AZURE_OPENAI_API_KEY_SEA": "new-sea", "SLACK_BOT_TOKEN": "new-bot", "CURSOR_SECRET": "c"})

    assert out.splitlines()[:2] == ["# Azure", "AZURE_OPENAI_ENDPOINT_SEA = https://sea.example"]
    assert "SLACK_CHANNEL_ID=C1" in out.splitlines()
    assert out.count("SLACK_BOT_TOKEN=") == 1
    assert dotenv_values(stream=io.StringIO(out)) == {
        "AZURE_OPENAI_ENDPOINT_SEA": "https://sea.example",
        "AZURE_OPENAI_API_KEY_SEA": "new-sea",
        "SLACK_BOT_TOKEN": "new-bot",
        "SLACK_CHANNEL_ID": "C1",
        "CURSOR_SECRET": "c",
    }


def test_replaces_a_multi_line_quoted_value_whole():
    text = 'FB_PRIVATE_KEY="-----BEGIN KEY-----\nabc\n-----END KEY-----\n"\nFB_PROJECT_ID=p\n'
    out = ps.merge(text, {"FB_PRIVATE_KEY": "new"})
    assert dotenv_values(stream=io.StringIO(out)) == {"FB_PRIVATE_KEY": "new", "FB_PROJECT_ID": "p"}


def test_values_round_trip_exactly():
    values = {
        "REAL_NEWLINES": "-----BEGIN-----\nabc\n-----END-----\n",
        "ESCAPED_NEWLINES": "-----BEGIN-----\\nabc\\n-----END-----\\n",
        "AWKWARD": 'has "quotes" # and a hash and spaces',
    }
    assert dotenv_values(stream=io.StringIO(ps.merge("", values))) == values


def test_keeps_another_keys_multi_line_value_verbatim():
    text = "NOTES='first\nTOKEN=old\nlast'\nTOKEN=stale\n"
    out = ps.merge(text, {"TOKEN": "new"})
    assert out.startswith("NOTES='first\nTOKEN=old\nlast'\n")
    assert dotenv_values(stream=io.StringIO(out)) == {"NOTES": "first\nTOKEN=old\nlast", "TOKEN": "new"}


def test_carriage_returns_round_trip():
    values = {"CRLF": "line1\r\nline2", "CR": "a\rb"}
    assert dotenv_values(stream=io.StringIO(ps.merge("", values))) == values


DEV_PROJECT = "schemessg-v3-dev"


@pytest.fixture
def app_config():
    return {
        "backend": {
            **dict.fromkeys(FUNCTIONS_REQUIRED | PROCESSOR_ONLY, "example"),
            **dict.fromkeys(FUNCTIONS_REQUIRED & URL_KEYS, "https://example.test"),
            "FB_PROJECT_ID": DEV_PROJECT,
        },
        "frontend": {
            **dict.fromkeys(FRONTEND_REQUIRED, "example"),
            "NEXT_PUBLIC_FIREBASE_PROJECT_ID": DEV_PROJECT,
            "NEXT_PUBLIC_API_BASE_URL": "https://example.test/functions?a=b",
        },
    }


@pytest.fixture
def local_files(tmp_path, monkeypatch):
    functions = tmp_path / "functions"
    frontend = tmp_path / "frontend"
    for directory in (functions, frontend):
        directory.mkdir()
    (functions / ".env.example").write_text("# example\nFB_PROJECT_ID=\nLOCAL_OPTION=keep\n")
    monkeypatch.setattr(ps, "FUNCTIONS", functions)
    monkeypatch.setattr(ps, "FRONTEND", frontend)
    return functions, frontend


@pytest.mark.parametrize(
    ("section", "key", "value", "diagnostic"),
    [
        ("backend", "FB_PRIVATE_KEY", "secret-value", "unsupported keys"),
        ("frontend", "NEXT_PUBLIC_UNAPPROVED", "private-value", "unsupported keys"),
        ("frontend", "NEXT_PUBLIC_FIREBASE_PROJECT_ID", "another-project", "does not match"),
        ("backend", "OPENAI_API_VERSION", "bad\nvalue", "single-line literal"),
        ("frontend", "NEXT_PUBLIC_FB_API_KEY", 42, "single-line literal"),
        ("frontend", "NEXT_PUBLIC_API_BASE_URL", "", "single-line literal"),
        ("frontend", "NEXT_PUBLIC_API_BASE_URL", "api.example.test/functions", "absolute HTTP"),
        ("backend", "AZURE_OPENAI_ENDPOINT_SEA", "https://example.test:wrong", "absolute HTTP"),
        ("backend", "LANGFUSE_BASE_URL", "ftp://example.test", "absolute HTTP"),
    ],
)
def test_rejects_invalid_config_without_printing_values(app_config, section, key, value, diagnostic):
    app_config[section][key] = value
    with pytest.raises(ValueError, match=diagnostic) as error:
        parse_app_config(json.dumps(app_config).encode(), DEV_PROJECT)
    if value:
        assert str(value) not in str(error.value)


def test_rejects_duplicate_keys():
    with pytest.raises(ValueError, match="duplicate key"):
        parse_app_config(b'{"backend": {}, "frontend": {}, "backend": {}}', DEV_PROJECT)


def test_local_pull_combines_config_and_runtime_credentials(
    app_config, local_files, monkeypatch, capsys,
):
    functions, frontend = local_files
    (functions / ".env.dev").write_text(
        "LOCAL_BACKEND_OPTION=keep\n"
        "LANGFUSE_BASE_URL=https://old.example.test\n"
        "SCHEMES_APP_CONFIG=old-blob\n"
    )
    (frontend / ".env.local").write_text(
        "LOCAL_FRONTEND_OPTION=keep\n"
        "NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID=old-measurement-id\n"
    )
    reads = []

    def access(project, name):
        assert project == DEV_PROJECT
        reads.append(name)
        value = json.dumps(app_config).encode() if name == ps.APP_CONFIG_SECRET else b"example-credential"
        return subprocess.CompletedProcess([], 0, value, b"")

    monkeypatch.setattr(ps, "access_secret", access)
    monkeypatch.setattr(ps, "gcloud", lambda *_: f"{ps.APP_CONFIG_SECRET}\nFB_PRIVATE_KEY\n")

    ps.main(["dev"])

    assert reads == [ps.APP_CONFIG_SECRET, "FB_PRIVATE_KEY"]
    assert dotenv_values(functions / ".env") == {
        **app_config["backend"], "FB_PRIVATE_KEY": "example-credential", "LOCAL_OPTION": "keep",
    }
    assert dotenv_values(functions / ".env.dev") == {
        **app_config["backend"], "FB_PRIVATE_KEY": "example-credential", "LOCAL_BACKEND_OPTION": "keep",
    }
    assert dotenv_values(frontend / ".env.local") == {
        **app_config["frontend"],
        "NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID": "",
        "LOCAL_FRONTEND_OPTION": "keep",
    }
    for path in (functions / ".env", functions / ".env.dev", frontend / ".env.local"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "example-credential" not in capsys.readouterr().out


@pytest.mark.parametrize("readable", [True, False])
def test_failed_config_pull_keeps_existing_files(app_config, local_files, monkeypatch, readable):
    functions, frontend = local_files
    paths = [functions / ".env", frontend / ".env.local"]
    for path in paths:
        path.write_text("KEEP=old\n")
    del app_config["backend"]["FB_CLIENT_EMAIL"]
    result = subprocess.CompletedProcess([], 0 if readable else 1, json.dumps(app_config).encode(), b"")
    monkeypatch.setattr(ps, "access_secret", lambda *_: result)

    with pytest.raises(SystemExit, match="FB_CLIENT_EMAIL" if readable else "Could not read SCHEMES_APP_CONFIG"):
        ps.main(["dev"])

    assert all(path.read_text() == "KEEP=old\n" for path in paths)


@pytest.mark.parametrize("key_readable", [True, False])
def test_dev_docker_setup_generates_credentials_from_secret_manager(
    app_config, local_files, monkeypatch, capsys, key_readable,
):
    functions, frontend = local_files
    app_config["backend"]["FB_TYPE"] = "service_account"
    key = b"example-private-key\\n"
    credential_path = functions / "creds.json"
    credential_path.write_text("previous")

    def access(project, name):
        assert project == DEV_PROJECT
        if name == ps.APP_CONFIG_SECRET:
            return subprocess.CompletedProcess([], 0, json.dumps(app_config).encode(), b"")
        if name == "FB_PRIVATE_KEY" and not key_readable:
            return subprocess.CompletedProcess([], 1, b"", b"PERMISSION_DENIED")
        return subprocess.CompletedProcess([], 0, key, b"")

    monkeypatch.setattr(ps, "access_secret", access)
    monkeypatch.setattr(ps, "gcloud", lambda *_: "FB_PRIVATE_KEY\nSLACK_BOT_TOKEN\n")

    if not key_readable:
        with pytest.raises(SystemExit, match="Docker setup requires"):
            ps.main(["dev", "--docker"])
        assert credential_path.read_text() == "previous"
        assert not (functions / ".env").exists()
        assert not (frontend / ".env.local").exists()
        return

    ps.main(["dev", "--docker"])

    credential = json.loads(credential_path.read_text())
    assert credential["project_id"] == DEV_PROJECT
    assert credential["type"] == "service_account"
    assert credential["private_key"] == "example-private-key\n"
    assert credential["client_email"] == app_config["backend"]["FB_CLIENT_EMAIL"]
    assert "api_key" not in credential
    assert stat.S_IMODE(credential_path.stat().st_mode) == 0o600
    assert "example-private-key" not in capsys.readouterr().out


def test_escaped_surrogate_in_config_keeps_all_env_files(app_config, local_files, monkeypatch):
    functions, frontend = local_files
    paths = [functions / ".env", functions / ".env.dev", frontend / ".env.local"]
    for path in paths:
        path.write_text("KEEP=old\n")
    app_config["frontend"]["NEXT_PUBLIC_FIREBASE_APP_ID"] = "example\ud800"
    payload = json.dumps(app_config).encode()
    monkeypatch.setattr(ps, "access_secret", lambda _, name: subprocess.CompletedProcess(
        [], 0, payload if name == ps.APP_CONFIG_SECRET else b"example-credential", b"",
    ))
    monkeypatch.setattr(ps, "gcloud", lambda *_: "FB_PRIVATE_KEY\n")

    with pytest.raises(SystemExit, match=r"frontend\.NEXT_PUBLIC_FIREBASE_APP_ID must be valid UTF-8"):
        ps.main(["dev"])

    assert all(path.read_text() == "KEEP=old\n" for path in paths)


@pytest.mark.parametrize(("environment", "project"), [("dev", DEV_PROJECT), ("prod", "schemessg")])
@pytest.mark.parametrize("consumer", ["functions", "frontend"])
def test_ci_config_is_scoped_to_its_consumer(
    app_config, local_files, tmp_path, monkeypatch, consumer, environment, project,
):
    functions, frontend = local_files
    github_env = tmp_path / "github-env"
    app_config["backend"]["FB_PROJECT_ID"] = project
    app_config["frontend"]["NEXT_PUBLIC_FIREBASE_PROJECT_ID"] = project
    monkeypatch.setenv("GITHUB_ENV", str(github_env))

    def access(requested_project, secret):
        assert (requested_project, secret) == (project, ps.APP_CONFIG_SECRET)
        return subprocess.CompletedProcess([], 0, json.dumps(app_config).encode(), b"")

    monkeypatch.setattr(ps, "access_secret", access)

    ps.main([environment, "--deploy", consumer])

    if consumer == "functions":
        assert dotenv_values(functions / ".env") == {
            key: value for key, value in app_config["backend"].items() if key not in PROCESSOR_ONLY
        }
        assert not github_env.exists()
    else:
        assert dotenv_values(github_env) == {**app_config["frontend"], "NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID": ""}
        assert not (functions / ".env").exists()
    assert not (frontend / ".env.local").exists()


def test_local_prod_pull_updates_only_runtime_credentials(local_files, monkeypatch):
    functions, frontend = local_files
    local_env = functions / ".env.prod"
    local_env.write_text("FB_PROJECT_ID=schemessg\nFB_PRIVATE_KEY=old\n")

    def access(project, name):
        assert (project, name) == ("schemessg", "FB_PRIVATE_KEY")
        return subprocess.CompletedProcess([], 0, b"example-credential", b"")

    monkeypatch.setattr(ps, "access_secret", access)
    monkeypatch.setattr(ps, "gcloud", lambda *_: f"{ps.APP_CONFIG_SECRET}\nFB_PRIVATE_KEY\n")

    ps.main(["prod"])

    assert dotenv_values(local_env) == {"FB_PROJECT_ID": "schemessg", "FB_PRIVATE_KEY": "example-credential"}
    assert not (functions / ".env").exists()
    assert not (frontend / ".env.local").exists()


@pytest.mark.parametrize(("environment", "project"), [("dev", DEV_PROJECT), ("prod", "schemessg")])
def test_processor_config_leaves_out_secret_names(app_config, local_files, tmp_path, monkeypatch, environment, project):
    functions, frontend = local_files
    out = tmp_path / "processor.json"
    app_config["backend"]["FB_PROJECT_ID"] = project
    app_config["frontend"]["NEXT_PUBLIC_FIREBASE_PROJECT_ID"] = project
    monkeypatch.setattr(
        ps, "access_secret", lambda *_: subprocess.CompletedProcess([], 0, json.dumps(app_config).encode(), b""),
    )

    def gcloud(*args):
        assert args[:4] == ("secrets", "list", "--project", project)
        return f"{ps.APP_CONFIG_SECRET}\nSLACK_CHANNEL_ID\nFB_PRIVATE_KEY\n"

    monkeypatch.setattr(ps, "gcloud", gcloud)

    ps.main([environment, "--deploy", "processor", "--out", str(out)])

    assert json.loads(out.read_text()) == {k: v for k, v in app_config["backend"].items() if k != "SLACK_CHANNEL_ID"}
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert not (functions / ".env").exists()
    assert not (frontend / ".env.local").exists()


def test_processor_config_fails_closed_without_the_secret_list(app_config, local_files, tmp_path, monkeypatch):
    out = tmp_path / "processor.json"
    monkeypatch.setattr(
        ps, "access_secret", lambda *_: subprocess.CompletedProcess([], 0, json.dumps(app_config).encode(), b""),
    )
    monkeypatch.setattr(ps, "gcloud", lambda *_: "")

    with pytest.raises(SystemExit, match="Could not list"):
        ps.main(["dev", "--deploy", "processor", "--out", str(out)])
    assert not out.exists()


@pytest.mark.parametrize("argv", [["dev", "--deploy", "processor"], ["dev", "--deploy", "functions", "--out", "x"]])
def test_out_goes_only_with_processor(argv):
    with pytest.raises(SystemExit):
        ps.main(argv)
