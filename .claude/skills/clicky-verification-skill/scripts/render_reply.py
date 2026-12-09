"""Offscreen proof of what a reply looks like, with no model call and no network.
Run (from the checkout being verified): .venv/Scripts/python <this file> --reply reply.txt --out <folder>
 --reply  a text file holding a model reply with Clicky's tags ([STEP:...], [CARD:...], [ANIMATE:n] + <scene name="n">{json}</scene>)
 --out    folder for the PNGs and report.txt (it is created; nothing in it is ever deleted by this script)
Writes card.png (the lesson card with every heading/note/step/formula) and scene-<name>.png (each scene at mid-time),
and prints what the parser found, so the evidence shows the tags parsed AND drew."""

import argparse
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))  # the checkout this skill lives in

from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from clicky.lesson_card import DEFAULT_TITLE, LessonCard  # noqa: E402
from clicky.scene import parse_scene  # noqa: E402
from clicky.scene_painter import ScenePainter  # noqa: E402
from clicky.visuals import extract_scene_blocks, parse_visual_reply  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--reply", required=True)
parser.add_argument("--out", required=True)
arguments = parser.parse_args()
if not Path(arguments.reply).is_file():
    sys.exit(f"FAIL: reply file not found: {arguments.reply}")
out = Path(arguments.out)
out.mkdir(parents=True, exist_ok=True)

app = QApplication.instance() or QApplication([])
text = Path(arguments.reply).read_text(encoding="utf-8")
reply = parse_visual_reply(text)
_, scenes = extract_scene_blocks(text)
report = [f"spoken chars: {len(reply.spoken_text)}", "events: " + ", ".join(f"{e.kind}@{e.fraction:.2f}" for e in reply.events)]

card = LessonCard(characters_per_second=10000, linger_seconds=60.0, fade_seconds=0.1)
card.show = lambda: None
adders = {
    "heading": card.add_heading, "note": card.add_note, "formula": card.add_formula, "step": card.add_step,
    "code": card.add_code, "table": card.add_table,
}
for event in reply.events:
    if event.kind in adders:
        adders[event.kind](event.text)
    elif event.kind in ("card", "title") and event.text and card.title == DEFAULT_TITLE:
        card.set_title(event.text)  # the reply's first [CARD] names the card, as in the app
card.resize(card.card_width, 900)
deadline = time.monotonic() + 3.0  # blocks reveal and sketches are timed: let them finish before the grab
while time.monotonic() < deadline:
    app.processEvents()
    time.sleep(0.01)
card.grab().save(str(out / "card.png"))
blocks = card.content_blocks()
report.append(f"card title: {card.title!r}; card blocks: {blocks}")
failed = False

for name, scene_json in scenes.items():
    scene = parse_scene(scene_json)
    if scene is None:
        report.append(f"scene {name}: FAILED to parse")
        failed = True
        continue
    image = QImage(640, 400, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    ScenePainter().paint(painter, QRectF(0, 0, 640, 400), scene, scene.duration * 0.5)
    painter.end()
    image.save(str(out / f"scene-{name}.png"))
    report.append(f"scene {name}: parsed, {len(scene.objects)} objects, painted to scene-{name}.png")

if not blocks and not scenes:
    report.append("FAIL: the reply drew nothing (no heading/note/step/formula and no named scene)")
    failed = True
(out / "report.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
print("\n".join(report))
sys.exit(1 if failed else 0)
