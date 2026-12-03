from pathlib import Path

from PIL import Image, ImageDraw

from tender_parser.image_processing import enhance_image


def test_enhance_image_upscales_and_reports_quality(tmp_path: Path) -> None:
    source = tmp_path / "photo.jpg"
    image = Image.new("RGB", (600, 400), "white")
    draw = ImageDraw.Draw(image)
    for row in range(80, 340, 50):
        draw.text((50, row), "Tender document 123456", fill="black")
    image.save(source, quality=80)

    result = enhance_image(
        source,
        tmp_path,
        min_short_side=800,
        max_long_side=2400,
        max_upscale=4.0,
    )

    assert result.path.is_file()
    assert result.metadata["preprocessed"] is True
    assert result.metadata["width"] >= 1200
    assert result.metadata["height"] >= 800
    assert result.metadata["upscale_factor"] >= 2.0
