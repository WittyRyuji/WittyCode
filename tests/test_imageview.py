# --------------------------------------------------------------------------
# Info      :   Headless decoding and bridge coverage for side-panel picture formats.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Headless decoding and bridge coverage for side-panel picture formats."""

import base64
import gzip
import io
import struct

import pytest
from PIL import Image

from desktop.ui.media import files
from desktop.ui.service.platform import AppError
from desktop.ui.media import pictures
from tests.test_app_files import conversation, run


@pytest.mark.parametrize(
    "suffix",
    [
        "APNG",
        "AVIF",
        "JFIF",
        "JPE",
        "CUR",
        "TIF",
        "TIFF",
        "TGA",
        "PBM",
        "PGM",
        "PPM",
        "XBM",
        "XPM",
        "ICNS",
        "WBMP",
        "SVGZ",
    ],
)
def test_format_classification(tmp_path, suffix):
    path = tmp_path / f"sample.{suffix}"
    path.touch()
    assert files.preview_kind(path) == "image"


def test_tiff_is_actually_converted_to_png(tmp_path):
    path = tmp_path / "sample.tiff"
    source = Image.new("RGB", (11, 7), (0x20, 0x80, 0xDE))
    source.save(path, "TIFF")
    header, payload = pictures.converted_picture(str(path)).split(",")
    assert header == "data:image/png;base64"
    with Image.open(io.BytesIO(base64.b64decode(payload))) as image:
        assert image.size == source.size and image.getpixel((0, 0)) == (0x20, 0x80, 0xDE, 255)


def test_tga_without_a_v2_footer_and_compressed_svg(tmp_path):
    tga = tmp_path / "sample.TGA"
    # One top-left-origin BGR pixel, deliberately without the v2 footer.
    tga.write_bytes(
        struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, 1, 1, 24, 32) + b"\xee\x99\x33"
    )
    svgz = tmp_path / "sample.svgz"
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8" fill="red"/></svg>'
    svgz.write_bytes(gzip.compress(svg))
    header, body = pictures.converted_picture(str(tga)).split(",", 1)
    assert header == "data:image/png;base64"
    with Image.open(io.BytesIO(base64.b64decode(body))) as image:
        assert image.size == (1, 1) and image.getpixel((0, 0)) == (0x33, 0x99, 0xEE, 255)
    header, body = pictures.converted_picture(str(svgz)).split(",", 1)
    assert header == "data:image/svg+xml;base64" and base64.b64decode(body) == svg


def test_icns_container_decodes_to_png(tmp_path):
    source = tmp_path / "sample.icns"
    Image.new("RGB", (128, 128), (0x26, 0x4A, 0x71)).save(source, "ICNS")
    url = pictures.converted_picture(str(source))
    with Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))) as image:
        assert image.width > 0 and image.height == image.width
        assert image.getpixel((0, 0)) == (0x26, 0x4A, 0x71, 255)


def test_wbmp_preserves_pixels_and_rejects_a_truncated_bitmap(tmp_path):
    source = tmp_path / "sample.wbmp"
    source.write_bytes(b"\x00\x00\x02\x02\x80\x40")
    _, body = pictures.converted_picture(str(source)).split(",", 1)
    with Image.open(io.BytesIO(base64.b64decode(body))) as image:
        assert image.size == (2, 2)
        assert image.getpixel((0, 0)) == image.getpixel((1, 1)) == (255, 255, 255, 255)
        assert image.getpixel((1, 0)) == image.getpixel((0, 1)) == (0, 0, 0, 255)
    source.write_bytes(b"\x00\x00\x02\x02\x80")
    with pytest.raises(files.FileProblem, match="不能在侧栏里预览"):
        pictures.converted_picture(str(source))


def test_pixel_limit_and_damaged_image(tmp_path):
    path = tmp_path / "huge.ppm"
    path.write_bytes(b"P6\n10000 10000\n255\n\x00")
    with pytest.raises(files.FileProblem, match="像素太多"):
        pictures.converted_picture(str(path))
    path = tmp_path / "broken.tiff"
    path.write_bytes(b"not an image")
    with pytest.raises(files.FileProblem, match="不能在侧栏里预览"):
        pictures.converted_picture(str(path))


def test_production_electron_thumbnail_bounds_the_size_and_retains_real_alpha():
    from core.prompt.attachment import Attachment
    from desktop.ui.service.electron_platform import ElectronPlatform
    from desktop.ui.service.service import Service

    platform = ElectronPlatform(Service(io.BytesIO()))
    for alpha in (123, 255):
        image = Image.new("RGBA", (640, 160), (23, 40, 50, alpha))
        attachment = Attachment(
            "image", "sample.png", media_type="image/png", data=pictures.encode(image)
        )
        thumb = platform.thumbnail(attachment)
        assert thumb is not None
        kind, body = thumb.uri.split(",", 1)
        assert kind == ("data:image/png;base64" if alpha < 255 else "data:image/jpeg;base64")
        with Image.open(io.BytesIO(base64.b64decode(body))) as output:
            assert output.size == (320, 80)
            assert output.convert("RGBA").getpixel((0, 0))[3] == alpha


def test_new_picture_routes_and_heic_message(tmp_path):
    async def scenario():
        core, cid, platform = await conversation(tmp_path)
        project = tmp_path / "proj"
        try:
            for name, mime in [
                ("sample.APNG", "image/apng"),
                ("sample.AVIF", "image/avif"),
                ("sample.JFIF", "image/jpeg"),
                ("sample.CUR", "image/x-icon"),
                ("sample.TIFF", "image/png"),
            ]:
                payload = b"sample"
                (project / name).write_bytes(payload)
                args = {"id": cid, "path": name}
                shown = await core.call("files.read", args)
                assert (shown["kind"], shown["size"]) == ("image", len(payload))
                page = await core.call("files.page", args)
                expected = (
                    "CONVERTED" if name.endswith(".TIFF") else base64.b64encode(payload).decode()
                )
                assert page["url"] == f"data:{mime};base64,{expected}"
            assert "picture:sample.TIFF" in platform.calls
            (project / "sample.HEIC").write_bytes(b"picture")
            with pytest.raises(AppError, match="HEIC 图片不能在侧栏里预览"):
                await core.call("files.read", {"id": cid, "path": "sample.HEIC"})
        finally:
            await core.shutdown()

    run(scenario())
