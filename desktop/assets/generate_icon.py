"""Generate Warm Espresso multi-resolution Windows icon and system tray icon."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ASSETS_DIR = Path(__file__).resolve().parent


def draw_icon(size: int = 512) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(size * 0.06)
    radius = int(size * 0.24)
    # Warm Espresso dark rounded square base (#2A1C14)
    draw.rounded_rectangle(
        (pad, pad, size - pad, size - pad),
        radius=radius,
        fill=(42, 28, 20, 255),
        outline=(244, 239, 230, 50),
        width=max(2, size // 64),
    )

    # Cream dot-matrix "M" emblem (#F4EFE6) + terracotta live dot (#A63A2B)
    dot_r = int(size * 0.055)
    cols = [0.26, 0.38, 0.50, 0.62, 0.74]
    rows = [0.30, 0.42, 0.54, 0.66, 0.78]
    active_dots = {
        (0, 0), (0, 1), (0, 2), (0, 3), (0, 4),
        (1, 1),
        (2, 2),
        (3, 1),
        (4, 0), (4, 1), (4, 2), (4, 3), (4, 4),
    }
    for cx_idx, cx in enumerate(cols):
        for cy_idx, cy in enumerate(rows):
            if (cx_idx, cy_idx) not in active_dots:
                continue
            x = int(size * cx)
            y = int(size * cy)
            draw.ellipse(
                (x - dot_r, y - dot_r, x + dot_r, y + dot_r),
                fill=(244, 239, 230, 255),
            )

    # Terracotta recording indicator dot top-right (#A63A2B)
    rx = int(size * 0.78)
    ry = int(size * 0.20)
    rr = int(size * 0.072)
    draw.ellipse(
        (rx - rr, ry - rr, rx + rr, ry + rr),
        fill=(166, 58, 43, 255),
        outline=(244, 239, 230, 220),
        width=max(1, size // 128),
    )
    return img


def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    master = draw_icon(512)
    ico_path = ASSETS_DIR / "minimote.ico"
    png_path = ASSETS_DIR / "minimote_tray.png"
    master.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    master.resize((64, 64), Image.Resampling.LANCZOS).save(png_path, format="PNG")
    print(f"Generated {ico_path} and {png_path}")


if __name__ == "__main__":
    main()
