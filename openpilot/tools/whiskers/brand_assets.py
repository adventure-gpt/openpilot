#!/usr/bin/env python3
"""Fit the operator's WhiskersPilot artwork to the 3X: openpilot/selfdrive/assets/whiskers. Only needed when the artwork changes.

  python openpilot/tools/whiskers/brand_assets.py /mnt/c/Users/brobb/Downloads/WhiskersPilotImages
  python openpilot/tools/whiskers/brand_assets.py /mnt/c/Users/brobb/Downloads/WhiskersPilotImages --web     WhiskersCloud's: tools/whiskers/cloud/web/assets

The 3X draws its screen on the CPU, so everything is brought to the size it is shown at here and not there. The results are ordinary files in
git and not in LFS (see .gitattributes): LFS objects live in comma's bucket, where this fork can't put any.
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

OUT = Path(__file__).parents[2] / "selfdrive/assets/whiskers"
SCREEN = (2160, 1080)
INK = np.array([5, 9, 22], dtype=np.float32)  # theme.INK
CARD_RADIUS = 32  # theme.RADIUS
WEB = Path(__file__).parent / "cloud/web/assets"
# every iPhone since the X, and the SE: width and height in points, pixels per point. An iPhone only takes a launch picture of exactly its size
IPHONES = ((375, 667, 2), (375, 812, 3), (390, 844, 3), (393, 852, 3), (402, 874, 3), (414, 896, 2), (414, 896, 3), (420, 912, 3), (428, 926, 3),
           (430, 932, 3), (440, 956, 3))
CYAN, MAGENTA = np.array([34, 211, 238]), np.array([236, 60, 196])


def save(image: Image.Image, name: str) -> None:
  image.save(OUT / name, optimize=True)
  print(f"{name:16} {image.width}x{image.height} {(OUT / name).stat().st_size // 1024} kB")


def background(source: Image.Image) -> Image.Image:
  """16:9 to 2:1, and quiet: text and cards go on top. It gives up some of the road at the bottom."""
  height = source.width // 2
  top = 40
  image = source.convert("RGB").crop((0, top, source.width, top + height)).resize(SCREEN, Image.Resampling.LANCZOS)
  pixels = np.asarray(image, dtype=np.float32)
  strength = np.full((SCREEN[1], 1, 1), 0.50, dtype=np.float32)
  strength[:320] = np.linspace(0.16, 0.50, 320)[:, None, None]  # darker behind the header
  return Image.fromarray((INK + (pixels - INK) * strength).clip(0, 255).astype(np.uint8))


def setup_art(source: Image.Image) -> Image.Image:
  """The driving cat, fading out to the left and to the top, where the card's text is."""
  image = source.convert("RGBA").crop((170, 330, 1024, 1024))
  image = image.resize((round(image.width * 0.8), round(image.height * 0.8)), Image.Resampling.LANCZOS)
  x, y = np.meshgrid(np.linspace(0, 1, image.width), np.linspace(0, 1, image.height))

  def smooth(value, low, high):
    t = np.clip((value - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)
  pixels = np.array(image)
  corner = Image.new("L", (image.width * 2, image.height * 2))
  ImageDraw.Draw(corner).rounded_rectangle((-200, -200, corner.width - 1, corner.height - 1), radius=2 * CARD_RADIUS, fill=255)
  shape = np.asarray(corner.resize(image.size, Image.Resampling.LANCZOS))
  left = 0.32 * smooth(y, 0.45, 0.85)  # the text reaches further to the right at the bottom
  pixels[..., 3] = (shape * smooth(x, left, left + 0.45) * smooth(y, 0.0, 0.22)).astype(np.uint8)
  return Image.fromarray(pixels)


def round_logo(source: Image.Image) -> Image.Image:
  """The same picture; only its circle gets a smooth edge."""
  mask = Image.new("L", (source.width * 4, source.height * 4))
  ImageDraw.Draw(mask).ellipse((8, 8, mask.width - 9, mask.height - 9), fill=255)
  image = source.convert("RGBA")
  colors = np.array(image)
  colors[..., 3] = np.asarray(mask.resize(source.size, Image.Resampling.LANCZOS))
  opaque = np.asarray(image)[..., 3] > 250
  assert opaque[colors[..., 3] > 250].mean() > 0.99, "the logo is not a circle"
  return Image.fromarray(colors)


def rounded(source: Image.Image, size: int) -> Image.Image:
  """The app icon without its black corners."""
  mask = Image.new("L", (source.width * 2, source.height * 2))
  ImageDraw.Draw(mask).rounded_rectangle((6, 6, mask.width - 7, mask.height - 7), radius=round(mask.width * 0.2), fill=255)
  image = source.convert("RGBA")
  image.putalpha(mask.resize(source.size, Image.Resampling.LANCZOS))
  return image.resize((size, size), Image.Resampling.LANCZOS)


def trimmed(source: Image.Image, height: int) -> Image.Image:
  """A badge cut to what is visible of it. The faint specks around it would only blur its edge."""
  pixels = np.array(source.convert("RGBA"))
  pixels[pixels[..., 3] < 24] = 0
  image = Image.fromarray(pixels)
  image = image.crop(Image.fromarray(pixels[..., 3]).point(lambda a: 255 if a > 40 else 0).getbbox())
  return image.resize((round(image.width * height / image.height), height), Image.Resampling.LANCZOS)


def ring(size: int, width: int) -> Image.Image:
  """The turning ring of the loading screen: a tail that grows from cyan into magenta."""
  s = size * 3
  y, x = np.mgrid[:s, :s] - (s - 1) / 2
  radius, turn = np.hypot(x, y), (np.arctan2(x, -y) / (2 * np.pi)) % 1.0
  middle = (s - 3 * width) / 2 - 3
  color = CYAN + (MAGENTA - CYAN) * np.clip(turn / 0.8, 0, 1)[..., None]
  alpha = np.where(np.abs(radius - middle) < 1.5 * width, np.clip(turn / 0.8, 0, 1) ** 1.5 * (turn < 0.8), 0)
  cap = np.array([np.sin(0.8 * 2 * np.pi), -np.cos(0.8 * 2 * np.pi)]) * middle
  alpha = np.where(np.hypot(x - cap[0], y - cap[1]) < 1.5 * width, 1, alpha)
  image = Image.fromarray(np.dstack((color, alpha * 255)).astype(np.uint8), "RGBA")
  return image.resize((size, size), Image.Resampling.LANCZOS)


def app_icon(source: Image.Image, size: int) -> Image.Image:
  """Square and without see-through parts: phones round off the corners themselves, and make see-through ones black."""
  edge = round(source.width * 0.03)
  image = source.convert("RGBA").crop((edge, edge, source.width - edge, source.height - edge))
  square = Image.new("RGBA", image.size, (*INK.astype(int).tolist(), 255))
  square.alpha_composite(image)
  return square.convert("RGB").resize((size, size), Image.Resampling.LANCZOS)


def launch(badge: Image.Image, width: int, height: int, scale: int) -> Image.Image:
  """What an iPhone shows while the web app starts: the badge on the color that the page then has."""
  image = Image.new("RGB", (width * scale, height * scale), tuple(INK.astype(int).tolist()))
  cat = trimmed(badge, 132 * scale)
  image.paste(cat, ((image.width - cat.width) // 2, (image.height - cat.height) // 2), cat)
  return image.quantize(96, dither=Image.Dither.NONE)


def web(folder: Path) -> None:
  WEB.mkdir(parents=True, exist_ok=True)
  images = {f.stem: Image.open(f) for f in folder.glob("*.png")}

  def keep(image: Image.Image, name: str, **how) -> None:
    image.save(WEB / name, **how)
    print(f"{name:24} {image.width}x{image.height} {(WEB / name).stat().st_size // 1024} kB")
  keep(trimmed(images["engaged_badge"], 160), "badge.webp", quality=86, method=6)
  keep(trimmed(images["off_badge"], 240), "asleep.webp", quality=84, method=6)
  keep(images["cat_driving_illustration"].convert("RGB").crop((0, 250, 1024, 1024)), "driving.webp", quality=74, method=6)
  keep(images["home_wallpaper"].convert("RGB"), "night.webp", quality=72, method=6)
  for size in (180, 192, 512):
    keep(app_icon(images["app_icon"], size).quantize(256), f"icon-{size}.png", optimize=True)
  for width, height, scale in IPHONES:
    keep(launch(images["engaged_badge"], width, height, scale), f"launch-{width}x{height}@{scale}.png", optimize=True)


def main(folder: Path) -> None:
  OUT.mkdir(exist_ok=True)
  images = {f.stem: Image.open(f) for f in folder.glob("*.png")}
  save(round_logo(images["whiskers_rlbot_logo"]), "logo.png")  # the main logo, never larger than its 256 pixels
  save(background(images["home_wallpaper"]), "background.png")
  save(setup_art(images["cat_driving_illustration"]), "setup.png")
  save(rounded(images["app_icon"], 128), "icon.png")  # the phone page
  save(trimmed(images["engaged_badge"], 150), "engaged.png")
  save(trimmed(images["off_badge"], 150), "off.png")
  save(trimmed(images["map_pin"], 300), "pin.png")
  save(ring(360, 12), "ring.png")


if __name__ == "__main__":
  (web if "--web" in sys.argv[2:] else main)(Path(sys.argv[1]))
