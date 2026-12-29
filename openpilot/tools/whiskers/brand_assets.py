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
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).parents[2] / "selfdrive/assets/whiskers"
SCREEN = (2160, 1080)
INK = np.array([5, 9, 22], dtype=np.float32)  # theme.INK
CARD_RADIUS = 32  # theme.RADIUS
WEB = Path(__file__).parent / "cloud/web/assets"
# every iPhone since the X, and the SE: width and height in points, pixels per point. An iPhone only takes a launch picture of exactly its size
IPHONES = ((375, 667, 2), (375, 812, 3), (390, 844, 3), (393, 852, 3), (402, 874, 3), (414, 896, 2), (414, 896, 3), (420, 912, 3), (428, 926, 3),
           (430, 932, 3), (440, 956, 3))
IPHONE_DUO = (466, 678, 3)  # closed. The size of a web app on its open screen isn't known
CYAN, MAGENTA = np.array([34, 211, 238]), np.array([236, 60, 196])
# the cloud that WhiskersCloud's cat looks out of, in parts of the picture's width: its lobes (middle and radius), and left, right, top and bottom of the
# rest. Its colors from left to right are those of the light on the cat's hood, in the light and in the shade
LOBES = ((0.300, 0.752, 0.130), (0.715, 0.722, 0.150), (0.505, 0.790, 0.120), (0.170, 0.822, 0.083), (0.838, 0.818, 0.087), (0.400, 0.850, 0.085),
         (0.610, 0.850, 0.095))
BANK = (0.085, 0.915, 0.735, 0.905)
LIT, SHADE = ((34, 211, 238), (112, 92, 246), (240, 56, 196)), ((0, 78, 142), (48, 34, 148), (128, 10, 116))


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


def smooth(value: np.ndarray, low: float, high: float) -> np.ndarray:
  t = np.clip((value - low) / (high - low), 0, 1)
  return t * t * (3 - 2 * t)


def blurred(values: np.ndarray, sigma: float) -> np.ndarray:
  """Gaussian, in floating point: Pillow's only knows whole steps of 255, which show in a glow this dark."""
  edge = int(4 * sigma) + 1
  wide = np.pad(values, edge)
  down, right = np.fft.fftfreq(wide.shape[0])[:, None], np.fft.rfftfreq(wide.shape[1])[None]
  return np.fft.irfft2(np.fft.rfft2(wide) * np.exp(-2 * (np.pi * sigma) ** 2 * (down**2 + right**2)), wide.shape)[edge:-edge, edge:-edge]


def over(below: np.ndarray, color: np.ndarray, alpha: np.ndarray) -> np.ndarray:
  return below * (1 - alpha[..., None]) + color * alpha[..., None]


def cloud_cat(badge: Image.Image, size: int, zoom: float = 1.0, sky: float = 1.0) -> tuple[Image.Image, Image.Image]:
  """WhiskersCloud's own picture: the cat with the sunglasses, looking out of a cloud of neon light. Square and without see-through parts, and as the
  second picture where the cat and the cloud are. zoom is their size in it, sky how much light there is behind them."""
  def between(colors: tuple) -> np.ndarray:
    left, middle, right = (np.array(c, dtype=np.float32) for c in colors)
    return (left + (middle - left) * smooth(x, 0.17, 0.52)[..., None]) * (1 - smooth(x, 0.48, 0.83)[..., None]) + right * smooth(x, 0.48, 0.83)[..., None]
  across = (np.arange(size, dtype=np.float32) + 0.5) / size
  at_x, at_y = np.meshgrid(across, across)
  x, y = (at_x - 0.5) / zoom + 0.5, (at_y - 0.5) / zoom + 0.5
  picture = np.zeros((size, size, 3), dtype=np.float32) + INK
  for left, top, reach, color in ((0, 0.38, 0.56, (0, 66, 108)), (1, 0.38, 0.56, (100, 8, 88)), (0.5, 0, 0.6, (16, 13, 54))):
    picture += sky * np.exp(-2.2 * (np.hypot(at_x - left, at_y - top) / reach) ** 2)[..., None] * np.array(color)

  cat = trimmed(badge, round(0.767 * zoom * size))
  layer = Image.new("RGBA", (size, size))
  layer.paste(cat, (round((size - cat.width) / 2), round((0.5 - 0.442 * zoom) * size)))
  pixels = np.asarray(layer, dtype=np.float32)
  there = pixels[..., 3] / 255
  lit = between(LIT)
  picture = over((picture + lit * (0.42 * blurred(there, 0.05 * zoom * size) * (1 - there))[..., None]).clip(0, 255), pixels[..., :3], there)

  # how far each place is from the cloud's edge, below zero inside, and how high the cloud is there. Both flow from one lobe into the next
  x0, x1, y0, y1 = BANK
  radius = (y1 - y0) / 2
  away = np.hypot(np.maximum(np.abs(x - 0.5) - ((x1 - x0) / 2 - radius), 0), y - (y0 + y1) / 2) - radius
  height = 0.8 * np.sqrt(np.maximum(radius**2 - (away + radius) ** 2, 0))
  for middle_x, middle_y, radius in LOBES:
    middle = np.hypot(x - middle_x, y - middle_y)
    near = np.clip(0.5 + 0.5 * (middle - radius - away) / 0.010, 0, 1)
    away = middle - radius + (away - middle + radius) * near - 0.010 * near * (1 - near)
    ball = 0.6 * np.sqrt(np.maximum(radius**2 - middle**2, 0))
    near = np.clip(0.5 + 0.5 * (ball - height) / 0.05, 0, 1)
    height = height + (ball - height) * near + 0.05 * near * (1 - near)
  away = np.maximum(away, y - y1)
  inside, out, deep = np.clip(0.5 - away * size * zoom, 0, 1), np.maximum(away, 0), np.maximum(-away, 0)

  picture *= (1 - 0.55 * np.exp(-out / 0.045) * (1 - inside))[..., None]  # its shadow on the cat, and its light
  picture += lit * ((0.42 * np.exp(-out / 0.030) + 0.45 * np.exp(-out / 0.008)) * (1 - inside))[..., None]
  down, right = np.gradient(blurred(np.where(away < 0, height, 0), 0.006 * zoom * size), 1 / (size * zoom))
  light = np.clip((0.44 * down + 0.60) / np.sqrt(1 + 0.3 * (down**2 + right**2)), 0, 1)  # from above
  light = ((0.10 + 1.02 * light) * (0.40 + 0.60 * smooth(y, y1 + 0.02, 0.66)))[..., None]
  shade = between(SHADE)
  color = np.where(light < 0.5, INK * 1.2 + (shade - INK * 1.2) * light / 0.5, shade + (lit - shade) * np.clip((light - 0.5) / 0.42, 0, 1))
  color += (255 - color) * 0.34 * np.clip((light - 0.86) / 0.22, 0, 1)
  color += (lit - color) * (0.55 * np.exp(-deep / 0.016))[..., None]
  tube = np.exp(-(((deep - 0.0045) / 0.005) ** 2)) * (0.62 + 0.38 * smooth(y, y1, 0.72))
  picture = over(picture.clip(0, 255), over(color, lit * 0.35 + 255 * 0.65, tube).clip(0, 255), inside)
  return Image.fromarray(picture.round().astype(np.uint8)), Image.fromarray((255 * np.maximum(there, inside)).round().astype(np.uint8))


def few_colors(image: Image.Image) -> Image.Image:
  """256 colors, a third of the size. They are chosen among the colors that there are and not by how often: most of it is nearly black, and the nose would
  turn grey. Where they aren't enough they are mixed out of neighboring pixels, or the cloud would fall apart into patches. In fur nobody sees the
  difference, and there it would only cost space. What is as good as INK becomes INK, the last color, so that it doesn't show where the picture ends."""
  pixels = np.array(image.convert("RGB"))
  pixels[(np.abs(pixels - INK) <= 3).all(axis=-1)] = INK
  colors = np.random.default_rng(0).permutation(np.unique(pixels.reshape(-1, 3) // 4, axis=0) * 4 + 2)
  side = int(len(colors) ** 0.5)
  chosen = Image.fromarray(colors[:side * side].reshape(side, side, 3)).quantize(255, method=Image.Quantize.MEDIANCUT, kmeans=1)
  palette = Image.new("P", (1, 1))
  palette.putpalette([*chosen.getpalette()[:3 * 255], *INK.astype(int).tolist()])
  mixed, nearest = (Image.fromarray(pixels).quantize(palette=palette, dither=how) for how in (Image.Dither.FLOYDSTEINBERG, Image.Dither.NONE))

  gray = np.asarray(image.convert("L"), dtype=np.float32)
  detail = sum(np.abs(np.diff(gray, 2, axis=axis, prepend=np.take(gray, [0], axis), append=np.take(gray, [-1], axis))) for axis in (0, 1))
  fur = Image.fromarray((8 * detail).clip(0, 255).astype(np.uint8)).filter(ImageFilter.BoxBlur(3)).point(lambda value: 255 if value > 20 else 0)
  mixed.paste(nearest, mask=fur.convert("1"))
  return mixed


def cloud_icons(badge: Image.Image) -> dict[str, Image.Image]:
  """For a Home Screen. A phone cuts the corners off itself, and Android may cut a maskable one down to the circle in its middle, four fifths wide."""
  icons = {}
  for name, zoom, sizes in (("icon-cloud", 1.0, (180, 192, 512)), ("icon-cloud-maskable", 0.72, (192, 512))):
    large = cloud_cat(badge, 1024, zoom)[0]
    for size in sizes:
      small = large.resize((size, size), Image.Resampling.LANCZOS)
      icons[f"{name}-{size}.png"] = few_colors(small) if size == 512 else small
  return icons


def cloud_emblem(badge: Image.Image, height: int) -> Image.Image:
  """The cat and its cloud alone, for the top of the page."""
  picture, there = cloud_cat(badge, 1024, sky=0)
  picture.putalpha(there)
  return trimmed(picture, height)


def launch(badge: Image.Image, width: int, height: int, scale: int) -> Image.Image:
  """What an iPhone shows while the web app starts: the badge on the color that the page then has."""
  image = Image.new("RGB", (width * scale, height * scale), tuple(INK.astype(int).tolist()))
  cat = trimmed(badge, 132 * scale)
  image.paste(cat, ((image.width - cat.width) // 2, (image.height - cat.height) // 2), cat)
  return image.quantize(96, dither=Image.Dither.NONE)


def cloud_launches(badge: Image.Image) -> dict[str, Image.Image]:
  """The same for WhiskersCloud: its cat, with its name as the top of the page has it."""
  pictures = {}
  for scale in (2, 3):
    side = 232 * scale
    sign = Image.new("RGB", (side, side + 40 * scale), tuple(INK.astype(int).tolist()))
    sign.paste(cloud_cat(badge, side, zoom=0.78, sky=0)[0], (0, 0))
    font = ImageFont.truetype(WEB / "inter.woff2", 28 * scale)
    font.set_variation_by_axes([750])
    spacing = -0.02 * 28 * scale
    at = (side - font.getlength("WhiskersCloud") - 12 * spacing) / 2
    assert at > 8 * scale, "the name is cut off"
    for i, letter in enumerate("WhiskersCloud"):
      ImageDraw.Draw(sign).text((at, side + 14 * scale), letter, font=font, fill="#f0f4fc" if i < 8 else "#22d3ee", anchor="ls")
      at += font.getlength(letter) + spacing
    sign = few_colors(sign)
    for width, height, _ in (size for size in (*IPHONES, IPHONE_DUO) if size[2] == scale):
      picture = Image.new("P", (width * scale, height * scale), 255)  # the palette's last color is INK
      picture.putpalette(sign.getpalette())
      picture.paste(sign, ((picture.width - sign.width) // 2, (picture.height - sign.height) // 2))
      pictures[f"splash-{width}x{height}@{scale}.png"] = picture
  return pictures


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
  for width, height, scale in IPHONES:  # the Agents page's (pipeline/ops), as badge.webp: it has icons of its own
    keep(launch(images["engaged_badge"], width, height, scale), f"launch-{width}x{height}@{scale}.png", optimize=True)
  badge = Image.open(folder / "originals/engaged_badge.png")  # larger than the other one
  keep(cloud_emblem(badge, 160), "emblem.webp", quality=88, method=6)
  for name, image in {**cloud_icons(badge), **cloud_launches(badge)}.items():
    keep(image, name, optimize=True)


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
