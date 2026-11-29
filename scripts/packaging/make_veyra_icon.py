"""Generate the multi-size Windows icon used by the Veyra desktop build."""
from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "assets" / "veyra.ico"


def render(size: int) -> Image.Image:
    image = Image.new("RGBA", (size, size), (8, 15, 11, 0))
    draw = ImageDraw.Draw(image)
    scale = size / 256
    def p(value: float) -> int:
        return round(value * scale)

    draw.rounded_rectangle((p(4), p(4), p(252), p(252)), radius=p(58),
                           fill=(10, 22, 15, 255), outline=(62, 103, 70, 255),
                           width=max(1, p(5)))
    draw.polygon([(p(128), p(17)), (p(216), p(72)), (p(235), p(153)),
                  (p(128), p(241)), (p(21), p(153)), (p(40), p(72))],
                 fill=(13, 69, 43, 255), outline=(205, 166, 88, 255))
    draw.line([(p(65), p(87)), (p(128), p(211)), (p(191), p(87))],
              fill=(232, 247, 225, 255), width=max(2, p(25)), joint="curve")
    draw.line([(p(61), p(76)), (p(128), p(118)), (p(195), p(76))],
              fill=(82, 226, 137, 255), width=max(2, p(13)), joint="curve")
    return image


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    master = render(256)
    master.save(OUT, format="ICO", sizes=[(16, 16), (24, 24), (32, 32),
                                         (48, 48), (64, 64), (128, 128),
                                         (256, 256)])
    print(f"created {OUT}")


if __name__ == "__main__":
    main()
