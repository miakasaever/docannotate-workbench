"""Draw the authored sample pages with Pillow and the chosen Noto Serif CJK face."""
import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--font', type=Path, required=True, help='Noto Serif CJK Regular TTC or SC OTF')
    parser.add_argument('--font-index', type=int, default=2, help='Use index 0 for an OTF font')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    title = ImageFont.truetype(str(args.font), 46, index=args.font_index)
    text = ImageFont.truetype(str(args.font), 36, index=args.font_index)
    content = [
        ('地理实验记录', '把两支温度计放在阴影里。'),
        ('比较测量结果', '同一时刻分别读数。'),
    ]
    for page, (heading, line) in enumerate(content, 1):
        sheet = Image.new('RGB', (720, 310), '#fbf9ef')
        canvas = ImageDraw.Draw(sheet)
        for y in (90, 188, 272):
            canvas.line((0, y, 720, y), fill='#c7d5cc', width=2)
        canvas.text((38, 25), heading, font=title, anchor='lt', fill='#103f43')
        canvas.text((50, 123), line, font=text, anchor='lt', fill='#263334')
        sheet.resize((360, 155), Image.Resampling.LANCZOS).save(args.out / f'page-{page}.png', optimize=True)


if __name__ == '__main__':
    main()
