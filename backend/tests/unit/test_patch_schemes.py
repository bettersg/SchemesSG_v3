"""patch_schemes: vocabulary and guard checks, dry run writes nothing, --write backs up and writes with a precondition."""

import json
from datetime import datetime, timezone

import pytest
from google.api_core.exceptions import FailedPrecondition, PermissionDenied

from scripts import patch_schemes as ps


class Snap:
    def __init__(self, doc_id, data, store):
        self.id, self._data, self.exists = doc_id, data, data is not None
        self.update_time = store.update_time
        self.reference = Ref(doc_id, store)

    def to_dict(self):
        return dict(self._data)


class Ref:
    def __init__(self, doc_id, store):
        self.id, self.store = doc_id, store

    def get(self):
        return Snap(self.id, self.store.docs.get(self.id), self.store)

    def update(self, data, option=None):
        if self.store.error is not None:
            raise self.store.error
        self.store.writes.append((self.id, data, option))
        doc = {**self.store.docs[self.id], **data}
        self.store.docs[self.id] = {f: v for f, v in doc.items() if v is not ps.DELETE_FIELD}


class FakeDb:
    def __init__(self, docs, error=None):
        self.docs, self.writes, self.error, self.update_time = dict(docs), [], error, "t0"

    def collection(self, name):
        assert name == "schemes"
        return self

    def document(self, doc_id):
        return Ref(doc_id, self)

    def write_option(self, **kwargs):
        return kwargs


HCG = {"summary": "Monthly cash grant", "llm_description": "up to $400 per month", "last_scraped_update": "old"}


@pytest.fixture
def run(monkeypatch, tmp_path):
    """Run main() against a FakeDb with a patch file; returns (db, backup dir)."""

    def _run(patch, docs, *flags, error=None):
        db = FakeDb(docs, error)
        monkeypatch.setattr(ps, "load_environment", lambda env: env)
        monkeypatch.setattr(ps, "firestore_client", lambda _name: db)
        path = tmp_path / "patch.json"
        path.write_text(json.dumps(patch))
        ps.main(["dev", str(path), "--backup-dir", str(tmp_path / "backups"), *flags])
        return db, tmp_path / "backups"

    return _run


@pytest.fixture
def restore(monkeypatch):
    """Run --restore with the one backup in a folder against the db that `run` patched."""

    def _restore(db, backups, *flags):
        db.writes.clear()
        monkeypatch.setattr(ps, "firestore_client", lambda _name: db)
        [backup] = backups.iterdir()
        ps.main(["dev", "--restore", str(backup), *flags])

    return _restore


def patch_hcg(**overrides):
    entry = {
        "label": "HCG",
        "expect": {"llm_description": "$400"},
        "set": {"summary": "Monthly cash grant of $200 to $600"},
    }
    return {"hcg": {**entry, **overrides}}


def test_dry_run_writes_nothing(run):
    db, backups = run(patch_hcg(), {"hcg": HCG})
    assert db.writes == []
    assert not backups.exists()


def test_write_backs_up_old_values_then_stamps_with_a_precondition(run):
    db, backups = run(patch_hcg(), {"hcg": HCG}, "--write")
    [(doc_id, data, option)] = db.writes
    assert doc_id == "hcg"
    assert data["summary"] == "Monthly cash grant of $200 to $600"
    assert data[ps.STAMP_FIELD] is ps.SERVER_TIMESTAMP
    assert option == {"last_update_time": "t0"}
    [backup] = backups.iterdir()
    assert json.loads(backup.read_text()) == {
        "hcg": {
            "old": {"summary": "Monthly cash grant"},
            "absent": [],
            "new": {"summary": "Monthly cash grant of $200 to $600"},
        }
    }


def test_failed_guard_skips_the_scheme(run, capsys):
    db, _ = run(patch_hcg(expect={"llm_description": "$800"}), {"hcg": HCG}, "--write")
    assert db.writes == []
    assert "guard failed" in capsys.readouterr().out


def test_scheme_edited_since_the_read_is_skipped_not_overwritten(run, capsys):
    db, backups = run(patch_hcg(), {"hcg": HCG}, "--write", error=FailedPrecondition("changed"))
    assert db.writes == []
    assert "wrote 0 of 1" in capsys.readouterr().out
    [backup] = backups.iterdir()
    assert json.loads(backup.read_text()) == {}  # restoring it cannot revert the edit that caused the skip


def test_other_write_errors_surface(run, tmp_path):
    with pytest.raises(PermissionDenied):
        run(patch_hcg(), {"hcg": HCG}, "--write", error=PermissionDenied("no"))
    [backup] = (tmp_path / "backups").iterdir()
    assert "hcg" in json.loads(backup.read_text())  # the write may have landed; restore checks before reverting


@pytest.mark.parametrize("overrides", [{"set": {"meta.note": "x"}}, {"expect": {"meta.note": "x"}}])
def test_dotted_fields_are_refused(run, overrides):
    with pytest.raises(SystemExit, match="dotted"):
        run(patch_hcg(**overrides), {"hcg": HCG}, "--write")


@pytest.mark.parametrize("value", [datetime(2025, 8, 10, tzinfo=timezone.utc), {"at": [b"x"]}])
def test_fields_json_cannot_round_trip_are_refused_before_any_write(run, tmp_path, value):
    with pytest.raises(SystemExit, match="approved_at"):
        run(patch_hcg(set={"approved_at": "2026-01-01"}), {"hcg": {**HCG, "approved_at": value}}, "--write")
    assert not (tmp_path / "backups").exists()


def test_unchanged_fields_are_not_written(run):
    db, _ = run(patch_hcg(set={"summary": "Monthly cash grant"}), {"hcg": HCG}, "--write")
    assert db.writes == []


def test_off_vocabulary_tags_are_refused_before_any_read(run):
    with pytest.raises(SystemExit, match="off-vocabulary"):
        run(patch_hcg(set={"scheme_type": ["Child and Youth Services"]}), {"hcg": HCG})


def test_tags_from_the_current_vocabulary_pass(run):
    db, _ = run(patch_hcg(set={"scheme_type": ["Caregiver Support"]}), {"hcg": HCG}, "--write")
    assert db.writes[0][1]["scheme_type"] == ["Caregiver Support"]


def test_prod_write_needs_the_project_confirmed():
    with pytest.raises(SystemExit):
        ps.parse_args(["prod", "patch.json", "--write"])
    assert ps.parse_args(["prod", "patch.json", "--write", "--confirm-project", "schemessg"]).write


def test_restore_puts_old_values_back_removes_added_fields_and_restamps(run, restore):
    db, backups = run(patch_hcg(set={"summary": "New", "phone": "123"}), {"hcg": HCG}, "--write")
    assert db.docs["hcg"]["phone"] == "123"
    restore(db, backups)
    assert db.writes == []  # dry run
    restore(db, backups, "--write")
    [(_, data, option)] = db.writes
    assert data[ps.STAMP_FIELD] is ps.SERVER_TIMESTAMP
    assert option == {"last_update_time": "t0"}
    assert {**db.docs["hcg"], ps.STAMP_FIELD: "old"} == HCG  # phone is gone, not null


def test_restore_skips_a_scheme_edited_since_the_patch(run, restore, capsys):
    db, backups = run(patch_hcg(), {"hcg": HCG}, "--write")
    db.docs["hcg"]["summary"] = "Approved suggestion"
    restore(db, backups, "--write")
    assert db.writes == []
    assert db.docs["hcg"]["summary"] == "Approved suggestion"
    out = capsys.readouterr().out
    assert "SKIP hcg" in out and "restored 0 of 1" in out


def test_restore_skips_a_scheme_edited_between_its_read_and_write(run, restore, capsys):
    db, backups = run(patch_hcg(), {"hcg": HCG}, "--write")
    db.error = FailedPrecondition("changed")
    restore(db, backups, "--write")
    assert "restored 0 of 1" in capsys.readouterr().out


def test_restore_refuses_a_backup_without_patched_values(monkeypatch, tmp_path):
    db = FakeDb({"hcg": HCG})
    monkeypatch.setattr(ps, "load_environment", lambda env: env)
    monkeypatch.setattr(ps, "firestore_client", lambda _name: db)
    backup = tmp_path / "backup.json"
    backup.write_text(json.dumps({"hcg": {"summary": "Monthly cash grant", "last_scraped_update": "old"}}))
    with pytest.raises(SystemExit, match="older backup format"):
        ps.main(["dev", "--restore", str(backup), "--write"])
    assert db.writes == []


def test_default_backups_land_in_the_gitignored_data_folder():
    assert ps.DEFAULT_BACKUP_DIR.parts[-2:] == ("data", "patches")
    assert (ps.DEFAULT_BACKUP_DIR.parents[1] / "AGENTS.md").exists()
