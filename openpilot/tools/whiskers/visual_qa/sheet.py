#!/usr/bin/env python3
"""Pictures next to each other on one sheet, each with its name, to look at many at once.  python sheet.py OUT.png [--high 900] [--across 5] PICTURE..."""
import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

parser = argparse.ArgumentParser()
parser.add_argument("out", type=Path)
parser.add_argument("pictures", type=Path, nargs="+")
parser.add_argument("--high", type=int, default=900)
parser.add_argument("--across", type=int, default=5)
parser.add_argument("--crop", type=int, default=0, help="at most this many times as high as wide")
args = parser.parse_args()
tiles = []
for path in args.pictures:
  picture = Image.open(path).convert("RGB")
  if args.crop:
    picture = picture.crop((0, 0, picture.width, min(picture.height, args.crop * picture.width)))
  picture.thumbnail((2000, args.high))
  tile = Image.new("RGB", (picture.width + 8, args.high + 24), (90, 90, 90))
  tile.paste(picture, (4, 22))
  ImageDraw.Draw(tile).text((5, 3), path.stem, fill=(255, 255, 120), font=ImageFont.load_default(13))
  tiles.append(tile)
rows = [tiles[i:i + args.across] for i in range(0, len(tiles), args.across)]
sheet = Image.new("RGB", (max(sum(t.width for t in row) for row in rows), sum(row[0].height for row in rows)), (60, 60, 60))
y = 0
for row in rows:
  x = 0
  for tile in row:
    sheet.paste(tile, (x, y))
    x += tile.width
  y += row[0].height
sheet.save(args.out)
print(args.out, sheet.size)
