from pathlib import Path
from PIL import Image, ImageDraw
from pypdf import PdfReader

project = Path(__file__).resolve().parents[1]
root = project / "tmp/pdfs"
files = []
for prefix, filename in (("api", "正式评测接口与调用说明.pdf"), ("technical", "正式评测系统技术方案.pdf")):
    count = len(PdfReader(project / "output/pdf" / filename).pages)
    files.extend(root / f"{prefix}-{index}.png" for index in range(1, count + 1))
canvas = Image.new("RGB", (900, ((len(files) + 2) // 3) * 450), "#dce3de")
draw = ImageDraw.Draw(canvas)
for index, path in enumerate(files):
    page = Image.open(path).convert("RGB")
    page.thumbnail((275, 405))
    x, y = (index % 3) * 300 + 12, (index // 3) * 450 + 25
    canvas.paste(page, (x, y))
    draw.text((x, y - 18), path.name, fill="black")
canvas.save(root / "contact-sheet.png")
