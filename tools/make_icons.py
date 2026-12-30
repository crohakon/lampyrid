"""Generate the PWA icons for the Lampyrid web app (optional; needs Pillow)."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "web" / "static"
OUT.mkdir(parents=True, exist_ok=True)


def make(size, name):
    s = size / 512.0
    img = Image.new("RGBA", (size, size), "#0e1113")
    d = ImageDraw.Draw(img)

    def sc(*v):
        return [int(x * s) for x in v]

    # glow ring
    d.ellipse(sc(120, 96, 392, 368), fill=None, outline="#1d5b45", width=max(2, int(14 * s)))
    # bulb glass
    d.ellipse(sc(156, 132, 356, 332), fill="#34d399")
    # highlight
    d.ellipse(sc(200, 172, 250, 222), fill="#a7f3d0")
    # bulb base
    d.rounded_rectangle(sc(214, 340, 298, 396), radius=int(14 * s), fill="#34d399")
    d.rectangle(sc(226, 396, 286, 416), fill="#34d399")
    # base stripes
    d.rectangle(sc(222, 358, 290, 366), fill="#0e1113")
    img.save(OUT / name)


make(192, "icon-192.png")
make(512, "icon-512.png")
print("wrote icons to", OUT)
