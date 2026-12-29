"""JARVIS's facts: kept in the Obsidian vault, shared between computers, never wiped by another copy."""

import json
import os
import random
from pathlib import Path

import pytest

from jarvis import compat

compat.activate()       # puts lviii/ on the import path


class Computer:
    """One computer running JARVIS, with its own working copy. `sync` is one load or save."""

    def __init__(self, ms, monkeypatch, name: str, home: Path, vault: Path | None, old: Path | None = None):
        self.ms, self.mp, self.name, self.vault, self.old = ms, monkeypatch, name, vault, old
        self.path = home / name / "memory" / "long_term.json"
        self.path.parent.mkdir(parents=True)

    def sync(self) -> None:
        self.mp.setattr(self.ms, "switched_off", lambda: False)
        self.mp.setattr(self.ms, "vault_dir", lambda: (self.vault, self.vault is not None))
        self.mp.setattr(self.ms, "sync_dir", lambda: self.old)
        self.mp.setattr(self.ms, "machine_name", lambda: self.name.split("-")[0])
        self.ms.sync(self.path, force=True)

    def facts(self) -> dict[str, str]:
        self.sync()
        return {f"{c}/{k}": v["value"] for c, items in json.loads(self.path.read_text("utf-8")).items()
                if isinstance(items, dict) for k, v in items.items()}

    def put(self, **facts: str) -> None:
        self.sync()
        data = json.loads(self.path.read_text("utf-8"))
        for ck, value in facts.items():
            cat, key = ck.split("__")
            data.setdefault(cat, {})[key] = {"value": value, "updated": "2026-12-28"}
        self.path.write_text(json.dumps(data), "utf-8")
        self.sync()

    def drop(self, cat: str, key: str) -> None:
        self.sync()
        data = json.loads(self.path.read_text("utf-8"))
        del data[cat][key]
        self.ms.forget(self.path, f"{cat}/{key}")
        self.path.write_text(json.dumps(data), "utf-8")
        self.sync()


@pytest.fixture
def clock(monkeypatch):
    """Every look at the clock is a second later, and so is every file written."""
    from memory import memory_sync as ms

    class Clock:
        now = 1_798_000_000.0

        def tick(self) -> float:
            self.now += 1
            return self.now

    c = Clock()
    monkeypatch.setattr(ms.time, "time", c.tick)
    real = ms._write_text

    def write(path, text, when=None):
        real(path, text)
        t = c.tick() if when is None else when
        os.utime(path, (t, t))

    monkeypatch.setattr(ms, "_write_text", write)
    monkeypatch.setattr(ms, "_notice", "")
    return c


@pytest.fixture
def make(monkeypatch, tmp_path, clock):
    from memory import memory_sync as ms

    def _make(name, vault: Path | None = tmp_path / "vault", old=None):
        if vault:
            vault.mkdir(exist_ok=True)
        return Computer(ms, monkeypatch, name, tmp_path, vault, old)

    return _make


def edit(clock, note: Path, change) -> None:
    note.write_text(change(note.read_text("utf-8")), "utf-8")
    t = clock.tick()
    os.utime(note, (t, t))


# --- the wipe of 28 December -----------------------------------------------------------------------------

@pytest.mark.parametrize("in_vault", [True, False])
def test_a_second_copy_with_no_memory_wipes_nothing(make, tmp_path, in_vault) -> None:
    old = tmp_path / "old"
    old.mkdir()
    where = {"old": old} if in_vault else {"vault": None, "old": old}
    real = make("Air", **where)
    real.put(identity__name="Sam", notes__a="1", notes__b="2", preferences__c="3", projects__d="4")
    fresh = make("Air-worktree", **where)          # same computer, same name, empty memory
    assert len(fresh.facts()) == 5
    assert len(real.facts()) == 5
    assert len(make("PC", **where).facts()) == 5


@pytest.mark.parametrize("content", [None, "{}", '{"identity": {"na'])
def test_a_lost_or_damaged_memory_file_is_put_back(make, content) -> None:
    pc = make("PC")
    pc.put(identity__name="Sam", notes__a="1", notes__b="2", preferences__c="3")
    if content is None:
        pc.path.unlink()
    else:
        pc.path.write_text(content, "utf-8")
    assert len(pc.facts()) == 4


def test_a_forgotten_fact_stays_forgotten_everywhere(make) -> None:
    pc, air = make("PC"), make("Air")
    pc.put(notes__wifi="old", notes__keep="yes")
    assert "notes/wifi" in air.facts()
    air.drop("notes", "wifi")
    assert pc.facts() == air.facts() == {"notes/keep": "yes"}
    assert "Wifi" not in (pc.vault / "JARVIS" / "Notes.md").read_text("utf-8")


@pytest.mark.parametrize("facts", [1, 3, 12])
def test_an_emptied_memory_file_forgets_nothing(make, facts) -> None:
    pc = make("PC")
    pc.put(**{f"notes__k{i}": str(i) for i in range(facts)})
    pc.path.write_text("{}", "utf-8")
    assert len(pc.facts()) == facts
    pc.path.write_text('{"identity": {}, "notes": {}, "sessions": []}', "utf-8")
    assert len(pc.facts()) == facts


def test_a_copy_that_fell_behind_brings_nothing_back(make) -> None:
    """Two copies on one computer write the same record file."""
    real, other = make("Air"), make("Air-worktree")
    real.put(notes__wifi="old", notes__drink="tea")
    other.sync()
    real.drop("notes", "wifi")
    real.put(notes__drink="coffee")
    assert other.facts() == real.facts() == {"notes/drink": "coffee"}


@pytest.mark.parametrize("in_vault", [True, False])
def test_facts_marked_forgotten_elsewhere_are_kept_in_a_file(make, tmp_path, in_vault) -> None:
    old = tmp_path / "old"
    old.mkdir()
    gone = {f"notes/k{i}": {"ts": 1_797_999_000.0, "deleted": True} for i in range(15)}
    (old / "Air.json").write_text(json.dumps({"entries": gone}))
    air = make("Air", old=old) if in_vault else make("Air", vault=None, old=old)
    before = {"notes": {f"k{i}": {"value": str(i), "updated": "2026-12-06"} for i in range(15)}}
    air.path.write_text(json.dumps(before), "utf-8")
    assert air.facts() == {}
    kept = list(air.path.parent.glob("long_term.before-*.json"))
    assert len(kept) == 1 and json.loads(kept[0].read_text("utf-8")) == before
    assert "15 facts" in air.ms._notice


def test_forgetting_while_the_vault_is_away_still_counts(make) -> None:
    pc, air = make("PC"), make("Air")
    pc.put(notes__a="1", notes__b="2")
    air.sync()
    vault, pc.vault = pc.vault, None
    data = json.loads(pc.path.read_text("utf-8"))
    del data["notes"]["a"]
    pc.ms.forget(pc.path, "notes/a")
    pc.path.write_text(json.dumps(data), "utf-8")
    pc.sync()
    pc.vault = vault
    assert pc.facts() == air.facts() == {"notes/b": "2"}


def test_a_briefing_already_given_does_not_come_back(make) -> None:
    pc = make("PC")
    pc.path.write_text(json.dumps({"sessions": [{"date": "2026-12-28", "summary": "x"}]}), "utf-8")
    pc.sync()
    pc.path.write_text('{"sessions": []}', "utf-8")
    pc.sync()
    assert not json.loads(pc.path.read_text("utf-8")).get("sessions")


# --- the vault --------------------------------------------------------------------------------------------

def old_record(folder: Path, name: str, entries: dict) -> None:
    (folder / f"{name}.json").write_text(json.dumps({"machine": name, "version": 1, "entries": entries}), "utf-8")


@pytest.mark.parametrize("arrived", ["everything", "only the notes", "only the records", "nothing yet"])
@pytest.mark.parametrize("memory", ["empty", "stale"])
def test_the_old_folder_undoes_nothing_when_a_second_computer_moves(make, tmp_path, clock, arrived, memory) -> None:
    """The Air has moved and holds 16 facts. Old code on the PC then marks 15 of them deleted in the old folder,
    with a later time. The PC's own move may begin before Syncthing has brought all of the vault."""
    old = tmp_path / "old"
    old.mkdir()
    air = make("Air", old=old)
    air.put(**{f"{cat}__k{i}": f"value {i}"
               for cat in ("identity", "preferences", "projects", "notes") for i in range(4)})
    facts, folder, away = air.facts(), air.vault / "JARVIS", tmp_path / "away"
    assert len(facts) == 16

    def marked_deleted() -> dict:
        return {ck: {"ts": clock.tick(), "deleted": True} for ck in sorted(facts)[:15]}

    old_record(old, "PC", marked_deleted())
    here = {"everything": (".md", ".json"), "only the notes": (".md",), "only the records": (".json",)}.get(arrived, ())
    late = [p.relative_to(folder) for p in folder.rglob("*") if p.is_file() and p.suffix not in here]
    for p in late:
        (away / p).parent.mkdir(parents=True, exist_ok=True)
        (folder / p).rename(away / p)
    old_record(old, "PC", marked_deleted())         # the old code ran once more before the update
    pc = make("PC", old=old)
    stale = {"notes": {"k0": {"value": "an older value", "updated": "2027-01-01"}}} if memory == "stale" else {}
    pc.path.write_text(json.dumps(stale), "utf-8")
    pc.sync()
    records = folder / ".sync" / "PC.json"
    assert not any(r.get("deleted") for r in json.loads(records.read_text("utf-8"))["entries"].values())
    for p in late:                                  # the rest arrives; the Air's own note wins
        (away / p).replace(folder / p)
    for _ in range(3):
        air.sync()
        pc.sync()
    assert air.facts() == facts and pc.facts() == facts

    old_record(old, "PC", marked_deleted())         # the old code runs again on the PC, and empties its memory
    pc.path.write_text("{}", "utf-8")
    for _ in range(3):
        pc.sync()
        air.sync()
    assert air.facts() == facts and pc.facts() == facts


def test_the_old_folder_adds_only_what_the_vault_does_not_know(make, tmp_path, clock) -> None:
    old = tmp_path / "old"
    old.mkdir()
    air = make("Air", old=old)
    air.put(notes__a="in the vault", notes__b="forgotten")
    air.drop("notes", "b")
    old_record(old, "PC", {f"notes/{k}": {"ts": clock.tick(), "data": {"value": f"old {k}", "updated": "2026-12-29"}}
                           for k in "abc"})
    pc = make("PC", old=old)
    assert pc.facts() == {"notes/a": "in the vault", "notes/c": "old c"} == air.facts()


def test_a_fact_forgotten_before_the_move_does_not_come_back_from_a_stale_copy(make, tmp_path, clock) -> None:
    old = tmp_path / "old"
    old.mkdir()
    (old / "PC.json").write_text(json.dumps({"machine": "PC", "version": 1, "entries": {
        "notes/a": {"ts": clock.tick(), "deleted": True}}}), "utf-8")
    air = make("Air", old=old)
    air.path.write_text(json.dumps({"notes": {"a": {"value": "1", "updated": "2026-12-01"},
                                              "b": {"value": "2", "updated": "2026-12-01"}}}), "utf-8")
    assert air.facts() == {"notes/b": "2"}
    assert "1" in json.loads(next(air.path.parent.glob("*.before-*")).read_text("utf-8"))["notes"]["a"]["value"]


def test_facts_move_from_the_old_folder_which_stays_as_it_was(make, tmp_path) -> None:
    old = tmp_path / "old"
    old.mkdir()
    before = make("Air", vault=None, old=old)
    before.put(identity__name="Sam", notes__gone="x")
    before.drop("notes", "gone")
    kept = {p.name: p.read_bytes() for p in old.iterdir()}

    pc = make("PC", old=old)
    pc.path.write_text(json.dumps({"notes": {"gone": {"value": "x", "updated": "2020-01-01"}}}), "utf-8")
    assert pc.facts() == {"identity/name": "Sam"}
    assert "- Name: Sam" in (pc.vault / "JARVIS" / "About me.md").read_text("utf-8")
    assert {p.name: p.read_bytes() for p in old.iterdir()} == kept


def test_edits_in_obsidian_count(make, clock) -> None:
    pc, air = make("PC"), make("Air")
    pc.put(preferences__favorite_browser="Chrome", preferences__drink="tea", preferences__pet="cat")
    air.sync()
    note = pc.vault / "JARVIS" / "Preferences.md"
    edit(clock, note, lambda t: "My own words.\n\n" + t.replace("Chrome", "Dia").replace("- Drink: tea\n", "")
         + "- Allergic to nuts\n- [ ] a checkbox is not a fact\n")
    want = {"preferences/favorite_browser": "Dia", "preferences/pet": "cat",
            "preferences/allergic_to_nuts": "Allergic to nuts"}
    assert pc.facts() == want
    assert air.facts() == want
    text = note.read_text("utf-8")
    assert text.startswith("My own words.") and "- [ ] a checkbox is not a fact" in text


@pytest.mark.parametrize("cut", [
    lambda t: t.split("- ")[0],
    lambda t: "\n".join(t.splitlines()[:6]) + "\n",
])
def test_a_note_that_was_cut_off_forgets_nothing(make, clock, cut) -> None:
    pc = make("PC")
    pc.put(**{f"notes__k{i}": str(i) for i in range(12)})
    note = pc.vault / "JARVIS" / "Notes.md"
    edit(clock, note, cut)
    assert len(pc.facts()) == 12
    assert note.read_text("utf-8").count("\n- K") == 12
    assert "put them back" in pc.ms._notice


def test_deleting_several_lines_on_purpose_works(make, clock) -> None:
    pc = make("PC")
    pc.put(**{f"notes__k{i}": str(i) for i in range(12)})
    edit(clock, pc.vault / "JARVIS" / "Notes.md",
         lambda t: "".join(x for x in t.splitlines(True) if x[:4] not in ("- K1", "- K2", "- K3")))
    assert len(pc.facts()) == 12 - 5       # K1, K10, K11, K2, K3


def test_an_unclosed_code_fence_hides_nothing(make, clock) -> None:
    pc = make("PC")
    pc.put(notes__a="1", notes__b="2")
    edit(clock, pc.vault / "JARVIS" / "Notes.md", lambda t: "```\n" + t)
    assert pc.facts() == {"notes/a": "1", "notes/b": "2"}


def test_a_line_the_user_wrote_beats_an_old_deletion(make, tmp_path, clock) -> None:
    old = tmp_path / "old"
    old.mkdir()
    (old / "Air.json").write_text(json.dumps({"entries": {
        "notes/wifi": {"ts": clock.now + 500, "deleted": True},
        "identity/name": {"ts": clock.now + 500, "data": {"value": "Samuel"}}}}))
    pc = make("PC", old=old)
    folder = pc.vault / "JARVIS"
    folder.mkdir()
    (folder / "Notes.md").write_text("- Wifi: under the router\n", "utf-8")
    (folder / "About me.md").write_text("- Name: Sam\n", "utf-8")
    for p in folder.iterdir():
        os.utime(p, (clock.now, clock.now))
    want = {"notes/wifi": "under the router", "identity/name": "Sam"}
    assert pc.facts() == want
    assert make("Air", old=old).facts() == want
    assert (folder / "Notes.md").read_text("utf-8") == "- Wifi: under the router\n"


def test_long_or_odd_keys_do_not_pile_up(make) -> None:
    pc = make("PC")
    pc.put(**{"notes__" + "very_long_key_" * 7 + "end": "x", "notes__" + "k" * 230: "y", "notes__Odd-Key!": "z: 1"})
    note = pc.vault / "JARVIS" / "Notes.md"
    first = note.read_text("utf-8")
    for _ in range(3):
        assert len(pc.facts()) == 3
    assert note.read_text("utf-8") == first


def test_a_trial_run_never_writes_in_the_vault(tmp_path) -> None:
    from plugins import obsidian_vault as ov
    settings = {"vault_path": str(tmp_path), "allow_writes": True}
    assert "switched off" in ov._write(tmp_path, "x", "hello", "create", settings, None)
    assert not ov._append_log(tmp_path, "x", settings) and list(tmp_path.iterdir()) == []


def test_a_new_value_goes_into_the_users_own_line(make, clock) -> None:
    pc = make("PC")
    pc.put(preferences__drink="tea")
    note = pc.vault / "JARVIS" / "Preferences.md"
    edit(clock, note, lambda t: t.replace("- Drink: tea", "* **Drink**: tea"))
    pc.put(preferences__drink="coffee")
    assert "* **Drink**: coffee" in note.read_text("utf-8")


def test_a_fact_whose_note_has_not_arrived_yet_is_not_forgotten(make) -> None:
    """The record can reach the other computer before the note does."""
    pc, air = make("PC"), make("Air")
    pc.put(notes__a="1")
    air.sync()
    note = pc.vault / "JARVIS" / "Notes.md"
    stale, stamp = note.read_bytes(), note.stat().st_mtime
    pc.put(notes__b="2")
    note.write_bytes(stale)
    os.utime(note, (stamp, stamp))
    assert air.facts() == {"notes/a": "1", "notes/b": "2"}
    assert pc.facts() == {"notes/a": "1", "notes/b": "2"}


def test_a_deleted_note_is_written_again(make) -> None:
    pc = make("PC")
    pc.put(notes__a="1")
    (pc.vault / "JARVIS" / "Notes.md").unlink()
    assert pc.facts() == {"notes/a": "1"}
    assert "- A: 1" in (pc.vault / "JARVIS" / "Notes.md").read_text("utf-8")


def test_a_conflict_copy_is_merged_and_put_away(make, clock) -> None:
    pc = make("PC")
    pc.put(notes__a="1")
    folder = pc.vault / "JARVIS"
    copy = folder / "Notes.sync-conflict-20261228-190000-ABC.md"
    copy.write_text("- A: 1\n- B: from the other computer\n", "utf-8")
    t = clock.tick()
    os.utime(copy, (t, t))
    assert pc.facts() == {"notes/a": "1", "notes/b": "from the other computer"}
    assert not copy.exists() and list(folder.glob("*conflict*")) == []


def test_nothing_is_written_when_nothing_changed(make) -> None:
    pc, air = make("PC"), make("Air")
    pc.put(identity__name="Sam", notes__a="1")
    air.sync()
    pc.sync()
    files = [p for p in pc.vault.rglob("*") if p.is_file()]
    stamps = [p.stat().st_mtime_ns for p in files]
    air.sync()
    pc.sync()
    assert [p.stat().st_mtime_ns for p in files] == stamps


def test_a_missing_vault_keeps_the_memory_and_catches_up(make, monkeypatch) -> None:
    from memory import memory_sync as ms
    pc = make("PC")
    pc.put(notes__a="1")
    vault = pc.vault
    monkeypatch.setattr(ms, "vault_dir", lambda: (None, True))
    monkeypatch.setattr(ms, "switched_off", lambda: False)
    data = json.loads(pc.path.read_text("utf-8"))
    data["notes"]["b"] = {"value": "2", "updated": "2026-12-28"}
    pc.path.write_text(json.dumps(data), "utf-8")
    assert ms.sync(pc.path, force=True) is False
    assert "vault can't be found" in ms.where()["note"]
    pc.vault = vault
    assert pc.facts() == {"notes/a": "1", "notes/b": "2"}


def test_the_vault_is_found_on_windows(monkeypatch, tmp_path) -> None:
    from memory import vault_notes as vn
    (tmp_path / "Notes").mkdir()
    cfg = tmp_path / "obsidian" / "obsidian.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"vaults": {"1": {"path": str(tmp_path / "Notes"), "ts": 1, "open": True}}}))
    monkeypatch.setattr(vn.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert vn.detect_vault() == tmp_path / "Notes"


def test_with_several_vaults_the_user_chooses(monkeypatch, tmp_path) -> None:
    from memory import config_manager as cm
    from memory import memory_sync as ms
    from memory import vault_notes as vn
    work, home = tmp_path / "Work", tmp_path / "Home"
    work.mkdir()
    home.mkdir()
    saved: list[str] = []
    monkeypatch.setattr(ms, "switched_off", lambda: False)
    monkeypatch.setattr(ms, "sync_dir", lambda: None)
    monkeypatch.setattr(vn, "vaults", lambda: [work, home])
    monkeypatch.setattr(cm, "get_plugin_setting", lambda *a: "")
    monkeypatch.setattr(cm, "get_memory_vault_dir", lambda: "")
    monkeypatch.setattr(cm, "save_memory_vault_dir", saved.append)
    assert ms.vault_dir() == (None, False) and saved == []
    assert "2 Obsidian vaults" in ms.where()["note"]
    (home / "JARVIS" / ".sync").mkdir(parents=True)     # the other computer's choice has synced over
    assert ms.vault_dir() == (home, True) and saved == [str(home)]


def test_tests_can_never_reach_the_real_memory() -> None:
    from memory import memory_sync as ms
    assert ms.switched_off() and ms.vault_dir() == (None, False) and ms.sync_dir() is None


# --- two computers at once, as Syncthing leaves them -------------------------------------------------------

@pytest.fixture
def pair(make, tmp_path, clock):
    """Two computers, each with its own copy of the vault, and an exchange like Syncthing's."""
    a, b = make("PC", tmp_path / "vault-pc"), make("Air", tmp_path / "vault-air")

    def files(c):
        return {p.relative_to(c.vault): p for p in c.vault.rglob("*") if p.is_file()}

    def send(src: Path, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        os.utime(dst, ns=(src.stat().st_mtime_ns,) * 2)

    def exchange(base: dict | None = None, late: str = "", winner=None) -> dict:
        """`base` is what the last exchange returned; `late`: whose records have not arrived."""
        base, fa, fb = base or {}, files(a), files(b)
        for rel in sorted({*fa, *fb, *base}):
            pa, pb = fa.get(rel), fb.get(rel)
            da, db = (p.read_bytes() if p else None for p in (pa, pb))
            if da == db or (late and rel.name == f"{late}.json"):
                continue
            changed_a, changed_b = da != base.get(rel), db != base.get(rel)
            if changed_a and changed_b and da is not None and db is not None:
                win, lose = (a, b) if (winner or b) is a else (b, a)
                old = lose.vault / rel
                send(old, old.with_name(f"{old.stem}.sync-conflict-20261228-190000-AAAAAAA{old.suffix}"))
                send(win.vault / rel, old)
            else:
                src, dst = (a, b) if changed_a else (b, a)
                if (src.vault / rel).exists():
                    send(src.vault / rel, dst.vault / rel)
                else:
                    (dst.vault / rel).unlink()
        # A file still on its way keeps its old base, or the next exchange would send the old one back.
        waiting = {rel: data for rel, data in base.items() if late and rel.name == f"{late}.json"}
        return {rel: p.read_bytes() for rel, p in files(a).items() if not late or rel.name != f"{late}.json"} | waiting

    return a, b, exchange


def settle(first, second, exchange, base):
    for _ in range(3):
        first.sync()
        base = exchange(base)
        second.sync()
        base = exchange(base)


@pytest.mark.parametrize("late", ["", "Air", "PC"])
@pytest.mark.parametrize("winner", [0, 1])
@pytest.mark.parametrize("first", [0, 1])
def test_both_learn_something_before_they_exchange(pair, late, winner, first) -> None:
    pc, air, exchange = pair
    pc.put(notes__a="1", notes__drink="tea", notes__wifi="old")
    base = exchange()
    air.sync()
    base = exchange(base)
    pc.sync()
    pc.put(notes__pc="learned on the PC")
    pc.put(notes__drink="coffee")
    pc.drop("notes", "wifi")
    air.put(notes__air="learned on the Air")
    base = exchange(base, late, (pc, air)[winner])
    order = (pc, air) if first == 0 else (air, pc)
    order[0].sync()
    settle(*order, exchange, base)
    want = {"notes/a": "1", "notes/drink": "coffee", "notes/pc": "learned on the PC",
            "notes/air": "learned on the Air"}
    assert pc.facts() == want
    assert air.facts() == want
    assert not list(pc.vault.rglob("JARVIS/*conflict*")) and not list(air.vault.rglob("JARVIS/*conflict*"))


@pytest.mark.parametrize("seed", range(40))
def test_nothing_is_lost_or_comes_back_whatever_the_order(pair, seed) -> None:
    pc, air, exchange = pair
    rng, want, base, n = random.Random(seed), {}, {}, 0
    for _ in range(6):
        for c, tag in ((pc, "p"), (air, "a")):      # each its own facts, so the right answer is known
            for _ in range(rng.randint(0, 3)):
                n += 1
                mine = [k for k in want if k.startswith(f"notes/{tag}")]
                what = rng.choice(["add", "add", "change", "drop"]) if mine else "add"
                ck = f"notes/{tag}{n}" if what == "add" else rng.choice(mine)
                if what == "drop":
                    c.drop("notes", ck.split("/")[1])
                    del want[ck]
                else:
                    c.put(**{ck.replace("/", "__"): str(n)})
                    want[ck] = str(n)
        base = exchange(base, winner=rng.choice([pc, air]))
        for c in rng.sample([pc, air], rng.randint(0, 2)):
            c.sync()
    settle(pc, air, exchange, exchange(base))
    assert pc.facts() == air.facts() == want


def test_removing_the_newest_line_counts_though_the_text_was_written_before(pair, clock) -> None:
    pc, air, exchange = pair
    pc.put(notes__a="1")
    pc.put(notes__b="2")
    base = exchange()
    air.sync()
    for _ in range(3):
        clock.tick()
    edit(clock, pc.vault / "JARVIS" / "Notes.md", lambda t: t.replace("- B: 2\n", ""))
    settle(pc, air, exchange, base)
    assert pc.facts() == air.facts() == {"notes/a": "1"}


def overruled(c) -> list[tuple]:
    path = c.path.with_name("changed_elsewhere.json")
    changes = json.loads(path.read_text("utf-8"))["changes"] if path.exists() else []
    return [(e["fact"], e["was"]["value"], (e["now"] or {}).get("value")) for e in changes]


def test_the_old_value_is_kept_when_a_note_changes_it(make, clock) -> None:
    pc = make("PC")
    pc.put(notes__a="1", notes__long="a sentence that is cut")
    note = pc.vault / "JARVIS" / "Notes.md"
    edit(clock, note, lambda t: t.split(" that is cut")[0])
    assert pc.facts()["notes/long"] == "a sentence"
    edit(clock, note, lambda t: t.split("- ")[0])
    assert pc.facts() == {}
    assert overruled(pc) == [("notes/long", "a sentence that is cut", "a sentence"),
                             ("notes/a", "1", None), ("notes/long", "a sentence", None)]


def test_a_damaged_list_of_old_values_is_set_aside_each_time(make, clock) -> None:
    pc = make("PC")
    pc.put(notes__a="first", notes__b="second", notes__c="third")
    note, log = pc.vault / "JARVIS" / "Notes.md", pc.path.with_name("changed_elsewhere.json")
    for line in ("- A: first\n", "- B: second\n", "- C: third\n"):
        if log.exists():
            log.write_text(log.read_text("utf-8")[:-20], "utf-8")
        edit(clock, note, lambda t, line=line: t.replace(line, ""))
        pc.sync()
    assert overruled(pc) == [("notes/c", "third", None)]
    assert "first" in log.with_name("changed_elsewhere.damaged.json").read_text("utf-8")
    assert "second" in log.with_name("changed_elsewhere.damaged-2.json").read_text("utf-8")


def test_a_list_of_old_values_in_use_elsewhere_makes_the_sync_wait(make, clock, monkeypatch) -> None:
    pc = make("PC")
    pc.put(notes__a="first", notes__b="second")
    note, log = pc.vault / "JARVIS" / "Notes.md", pc.path.with_name("changed_elsewhere.json")
    edit(clock, note, lambda t: t.replace("- A: first\n", ""))
    pc.sync()
    edit(clock, note, lambda t: t.replace("- B: second\n", ""))
    files = [p for p in (*pc.vault.rglob("*"), *pc.path.parent.iterdir()) if p.is_file()]
    before, real = {p: p.read_bytes() for p in files}, Path.read_text

    def locked(self, *a, **k):
        if self == log:
            raise PermissionError("in use by another program")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", locked)
    pc.sync()
    monkeypatch.setattr(Path, "read_text", real)
    assert {p: p.read_bytes() for p in files} == before
    assert not list(log.parent.glob("*damaged*"))
    assert pc.facts() == {}
    assert overruled(pc) == [("notes/a", "first", None), ("notes/b", "second", None)]


def test_the_old_value_is_kept_without_a_vault_too(make, tmp_path, monkeypatch, clock) -> None:
    old = tmp_path / "old"
    old.mkdir()
    air = make("Air", vault=None, old=old)
    air.put(notes__a="1")
    (old / "PC.json").write_text(json.dumps({"entries": {"notes/a": {"ts": clock.now + 50, "deleted": True}}}))
    assert air.facts() == {} and overruled(air) == [("notes/a", "1", None)]
    monkeypatch.setattr(air.ms, "_notice", "15 facts are kept in a file.")
    monkeypatch.setattr(air.ms.notes, "vaults", lambda: [tmp_path, tmp_path])
    assert air.ms.where()["note"].startswith("15 facts are kept in a file. You have 2 Obsidian vaults")


def test_what_jarvis_was_told_here_is_not_logged(make) -> None:
    pc = make("PC")
    pc.put(notes__a="1")
    pc.put(notes__a="2")
    pc.drop("notes", "a")
    assert overruled(pc) == []


# --- what is worth remembering ---------------------------------------------------------------------------

@pytest.mark.parametrize("said, cat, key, value", [
    ("Could you turn on the fan for me?", "notes", "fan_status", "on"),
    ("turn the fan speed to 5", "preferences", "fan_speed", "5"),
    ("Right, now switch off the lamp.", "notes", "lamp_state", "User turned the lamp off"),
    ("I want you to set the brightness to 20%", "preferences", "brightness", "20%"),
    ("search for the latest news on Nvidia", "projects", "research_topic", "Nvidia news"),
    ("What's the weather in Tokyo?", "wishes", "travel", "Tokyo"),
    ("帮我打开风扇", "notes", "fan", "on"),
    ("", "notes", "bedroom_light", "turned on"),
])
def test_throwaway_things_are_not_kept(said, cat, key, value) -> None:
    from memory.saving import why_not
    assert why_not(cat, key, value, said)


@pytest.mark.parametrize("said, cat, key, value", [
    ("I like the fan on low at night", "preferences", "fan_at_night", "low"),
    ("Remember that the light means the fan's light", "notes", "light_meaning", "the fan's light"),
    ("My sister is called Mei", "relationships", "sister_name", "Mei"),
    ("I'm learning Angular from the basics", "projects", "learning", "Angular basics"),
    ("Can you turn it down, I always want the volume low in the morning", "preferences", "morning_volume", "low"),
    ("I live in Singapore", "identity", "city", "Singapore"),
    ("we're moving house in March", "wishes", "moving", "House move in March"),
    ("No, I mean Chu Lai, the home app", "notes", "chu_lai", "The user's home app"),
    ("我喜欢晚上开小风扇", "preferences", "fan_at_night", "low"),
    ("turn on the fan", "identity", "language", "English"),
])
def test_lasting_things_are_kept(said, cat, key, value) -> None:
    from memory.saving import why_not
    assert why_not(cat, key, value, said) == ""


@pytest.fixture
def store(monkeypatch, tmp_path):
    from memory import memory_manager as mm
    from memory import saving
    monkeypatch.setattr(mm, "MEMORY_PATH", tmp_path / "long_term.json")
    monkeypatch.setattr(saving, "_last", None)
    return saving, mm


def test_forget_that_takes_back_the_last_fact(store) -> None:
    saving, mm = store
    shown: list[str] = []
    saving.save({"category": "preferences", "key": "drink", "value": "tea"}, "I like tea", shown.append)
    saving.save({"category": "preferences", "key": "drink", "value": "coffee"}, "I like coffee", shown.append)
    saving.save({"action": "forget"}, "forget that", shown.append)
    assert mm.load_memory()["preferences"]["drink"]["value"] == "tea"
    saving.save({"action": "forget", "key": "drink"}, "forget my drink", shown.append)
    assert "drink" not in mm.load_memory()["preferences"]
    assert shown == ["Remembered: Drink: tea", "Remembered: Drink: coffee", "Put back: Drink: tea",
                     "Forgotten: drink"]
    assert "Nothing was saved" in saving.save({"action": "forget"})


def test_an_unknown_subject_goes_to_notes(store) -> None:
    saving, mm = store
    saving.save({"category": "music", "key": "Favourite Band", "value": "Muse"}, "My favourite band is Muse")
    assert mm.load_memory()["notes"]["favourite_band"]["value"] == "Muse"


# --- the Private folder ---------------------------------------------------------------------------------

@pytest.mark.parametrize("folder", ["JARVIS/Private", "jarvis/private/deeper"])
def test_no_answer_or_prompt_holds_anything_from_the_private_folder(tmp_path, monkeypatch, folder) -> None:
    from plugins import obsidian_vault as ov
    secret = tmp_path / folder / "Hidden page.md"
    secret.parent.mkdir(parents=True)
    secret.write_text("- Code word: zebra\n", "utf-8")
    (tmp_path / "Open.md").write_text("- Animal: horse\n", "utf-8")
    settings = {"vault_path": str(tmp_path), "allow_writes": True, "writable_folders": f"wiki, {folder}"}
    monkeypatch.setattr(ov, "_settings", lambda: settings)
    monkeypatch.setattr(ov, "_writes_on", lambda s: True)
    asks = [{"action": "search", "query": "zebra"}, {"action": "recent"}, {"action": "list", "folder": folder},
            {"action": "list", "folder": folder.split("/")[0]}, {"action": "list", "folder": f"wiki/../{folder}"},
            *({"action": "read", "note": n} for n in ("Hidden page", "hidden", f"{folder}/Hidden page",
                                                      f"wiki/../{folder}/Hidden page")),
            *({"action": "write", "note": f"{folder}/Hidden page", "content": "x", "mode": m}
              for m in ("create", "append", "replace"))]
    (tmp_path / "wiki").mkdir()
    for ask in asks:
        said = ov.run(ask)
        said = said.replace(str(ask.get("query") or ask.get("note") or ask.get("folder")), "")  # what was asked
        assert not any(w in said.lower() for w in ("zebra", "hidden", "private/")), ask
    assert "zebra" not in ov.prompt_context()
    assert secret.read_text("utf-8") == "- Code word: zebra\n"
    assert "horse" in ov.run({"action": "read", "note": "Open"})


@pytest.mark.parametrize("vault, private", [
    ("Outer", "Outer/Inner/JARVIS/Private"),        # a vault inside another vault
    ("Outer/JARVIS", "Outer/JARVIS/Private"),       # the JARVIS folder itself chosen as the vault
])
def test_the_private_folder_stays_out_wherever_the_vault_starts(tmp_path, monkeypatch, vault, private) -> None:
    from plugins import obsidian_vault as ov
    root, secret = tmp_path / vault, tmp_path / private / "Hidden.md"
    secret.parent.mkdir(parents=True)
    secret.write_text("- Code word: zebra\n", "utf-8")
    (root / "wiki").mkdir()
    for link in (root / "me.md", root / "wiki" / "index.md"):
        try:
            link.symlink_to(secret)
        except OSError:                 # Windows without the right to make links
            pass
    monkeypatch.setattr(ov, "_settings", lambda: {"vault_path": str(root)})
    ref = secret.relative_to(root).as_posix()
    for ask in ({"action": "search", "query": "zebra"}, {"action": "recent"}, {"action": "read", "note": ref},
                {"action": "read", "note": "me"}):
        assert "code word" not in ov.run(ask).lower() and "Hidden.md" not in ov.run(ask).replace(ref, ""), ask
    assert "zebra" not in ov.prompt_context()


def test_the_private_folder_is_not_taken_into_memory(make) -> None:
    pc = make("PC")
    pc.put(notes__a="1")
    private = pc.vault / "JARVIS" / "Private" / "Notes.md"
    private.parent.mkdir()
    private.write_text("- B: 2\n", "utf-8")
    assert pc.facts() == {"notes/a": "1"}
    assert private.read_text("utf-8") == "- B: 2\n"
