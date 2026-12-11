"""file_processor: images reach every model as bytes, and a scanned PDF is read from its pages."""

from __future__ import annotations

import importlib

import pytest

from jarvis import compat


@pytest.fixture
def fp(monkeypatch: pytest.MonkeyPatch):
    compat.activate()
    mod = importlib.import_module("actions.file_processor")
    sent: list = []

    class Model:
        def generate_content(self, contents):
            sent.append(contents)

            class R:
                text = "A letter about the dentist."
            return R()

    monkeypatch.setattr(mod, "_gemini_client", lambda tier=None: Model())
    mod.sent = sent
    return mod


def test_a_scanned_pdf_is_read_from_its_page_images(fp, tmp_path) -> None:
    from PIL import Image

    pdf = tmp_path / "document.pdf"
    Image.new("RGB", (400, 300), "white").save(pdf)          # pictures only, no text layer
    assert fp._process_pdf(pdf, "summarize", {}) == "A letter about the dentist."
    contents = fp.sent[-1]
    assert "scanned PDF" in contents[0]
    assert contents[1].inline_data.mime_type == "image/jpeg" and contents[1].inline_data.data


def test_an_image_is_sent_as_bytes_not_a_pil_object(fp, tmp_path) -> None:
    from PIL import Image

    png = tmp_path / "x.png"
    Image.new("RGB", (8, 8), "red").save(png)
    fp._process_image(png, "describe", {})
    part = fp.sent[-1][1]
    assert part.inline_data.mime_type == "image/png" and part.inline_data.data.startswith(b"\x89PNG")
