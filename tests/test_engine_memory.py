"""The console's memory lines: RAM and Windows' commit limit, and nothing but names and sizes."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from jarvis.engines import memory

G = 10**9


@pytest.fixture
def pc(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Windows PC whose RAM looks free while its commit limit is nearly reached."""
    def program(name: str | None, private: int, rss: int):
        return SimpleNamespace(info={"name": name, "memory_info": SimpleNamespace(private=private * G, rss=rss * G)})

    running = [program("python.exe", 9, 3), program("chrome.exe", 1, 1), program("chrome.exe", 2, 1),
               SimpleNamespace(info={"name": "System", "memory_info": None}),
               *(program(f"small{i}.exe", 0, 0) for i in range(6))]
    monkeypatch.setattr(memory, "WINDOWS", True)
    monkeypatch.setattr(memory, "_registry", lambda: [r"\??\C:\pagefile.sys", r"?:\pagefile.sys"])
    monkeypatch.setattr(memory, "_commit", lambda: {"limit": 36 * G, "left": 5 * G, "page_file": 4 * G})
    monkeypatch.setattr(memory.psutil, "process_iter", lambda attrs: running)
    monkeypatch.setattr(memory.psutil, "virtual_memory", lambda: SimpleNamespace(total=32 * G, available=17 * G))
    monkeypatch.setattr(memory.psutil, "Process", lambda: SimpleNamespace(memory_info=lambda: SimpleNamespace(
        private=9 * G, rss=3 * G)))
    monkeypatch.setattr(memory.shutil, "disk_usage", lambda drive: SimpleNamespace(free=6 * G))


def test_a_shortage_shows_ram_commit_page_file_disk_and_private_memory(pc) -> None:
    line = memory.shortage_line()
    assert line.startswith("[Engines] memory: RAM 17.0 of 32.0 GB available; commit 5.0 of 36.0 GB left; "
                           "page file 4.0 GB on C: (6 GB free); "
                           "most held by python.exe 9.0 GB, chrome.exe 3.0 GB")
    assert line.count(".exe") == 5


def test_before_a_load_jarvis_own_memory_is_shown(pc) -> None:
    assert memory.before_line() == ("[Engines] before loading: JARVIS uses 3.0 GB (9.0 GB commit), 17.0 GB RAM free, "
                                    "5.0 GB commit left")


def test_a_figure_that_cannot_be_read_is_left_out(pc, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_):
        raise OSError("no")

    monkeypatch.setattr(memory, "_commit", refuse)
    monkeypatch.setattr(memory.shutil, "disk_usage", refuse)
    monkeypatch.setattr(memory.psutil, "process_iter", refuse)
    assert memory.shortage_line() == "[Engines] memory: RAM 17.0 of 32.0 GB available"
    assert memory.before_line().endswith("17.0 GB RAM free")


@pytest.mark.parametrize(("left", "available", "short"), [(6, 10, True), (20, 10, False)])
def test_the_page_file_is_the_limit_when_less_commit_than_ram_is_left(pc, monkeypatch, left, available, short) -> None:
    monkeypatch.setattr(memory, "_commit", lambda: {"limit": 47 * G, "left": left * G, "page_file": 14 * G})
    monkeypatch.setattr(memory.psutil, "virtual_memory", lambda: SimpleNamespace(total=33 * G, available=available * G))
    assert memory.page_file_short() is short
    monkeypatch.setattr(memory, "_commit", dict)        # not Windows
    assert memory.page_file_short() is False


def test_the_voice_line_shows_pytorch_and_commit(pc) -> None:
    assert memory.voice_line("ready", 4 * G, 5 * G) == (
        "[Engines] voice ready: 4.0 GB in use on the graphics card, 5.0 GB held by PyTorch, "
        "JARVIS uses 9.0 GB of commit")


def test_every_page_file_drive_is_named(pc, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memory, "_registry", lambda: [r"\??\D:\pagefile.sys", r"c:\pagefile.sys 4096 8192"])
    assert memory.page_file_drives() == ["C:", "D:"]
    assert memory.page_file_advice() == ("Close some apps or make the page file on C: (6 GB free) and D: (6 GB free) "
                                         "bigger.")
    assert "page file 4.0 GB on C: (6 GB free) and D: (6 GB free)" in memory.shortage_line()


def test_without_the_registry_the_system_drive_is_named(pc, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse() -> list[str]:
        raise OSError("no")

    monkeypatch.setattr(memory, "_registry", refuse)
    monkeypatch.setenv("SystemDrive", "E:")
    assert memory.page_file_drives() == ["E:"]


def test_what_a_program_can_get_is_the_smaller_of_ram_and_commit(pc, monkeypatch: pytest.MonkeyPatch) -> None:
    assert memory.room() == 5 * G
    monkeypatch.setattr(memory, "_commit", dict)
    assert memory.room() == 17 * G
