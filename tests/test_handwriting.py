from pathlib import Path

from PIL import Image, ImageDraw

from tender_parser.handwriting import segment_text_lines


def test_segments_separate_handwritten_lines(tmp_path: Path) -> None:
    source = tmp_path / "lines.png"
    image = Image.new("L", (1200, 600), "white")
    draw = ImageDraw.Draw(image)
    for top in (80, 250, 420):
        for left in range(60, 1000, 35):
            draw.rectangle((left, top, left + 18, top + 45), fill="black")
    image.save(source)

    regions = segment_text_lines(source, max_lines=10)

    assert len(regions) == 3
    assert regions[0].top < regions[1].top < regions[2].top
