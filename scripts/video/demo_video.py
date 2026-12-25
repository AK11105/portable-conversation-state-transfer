"""Record the PCST demo video from real runs.

Every terminal frame shows a command this script actually ran and the output it actually printed, captured at
record time. Web UI frames are the running `pcst ui` page: its DOM, built by the page's own JavaScript from the
live server (scripts/video/ui_snapshots.js, in jsdom), rendered to an image with WeasyPrint. They are rendered
without a browser because none could be installed where the video was made; a print stylesheet keeps the same
three-panel layout.

    python scripts/video/demo_video.py                   # installs pcst from GitHub into a fresh venv
    python scripts/video/demo_video.py --local           # installs from this checkout instead

Needs: ffmpeg, node with jsdom (NODE_PATH), and Pillow + WeasyPrint + pdftoppm for the UI frames.
Writes docs/assets/pcst-demo.mp4 and docs/assets/pcst-demo.gif.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
REPO_URL = "https://github.com/AK11105/portable-conversation-state-transfer"
W, H, FPS = 1280, 720, 15

MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
SANS_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
F_MONO = ImageFont.truetype(MONO, 14)
F_CAP = ImageFont.truetype(SANS, 21)
F_SMALL = ImageFont.truetype(SANS, 15)

BG, TERM_BG, BAR = (22, 24, 30), (13, 17, 23), (32, 35, 43)
FG, PROMPT, CMD = (201, 209, 217), (126, 231, 135), (240, 246, 252)
STYLES = [  # (pattern, colour) applied to output lines
    (re.compile(r"\[REDACTED:[a-z_]+\]"), (255, 123, 114)),
    (re.compile(r"the chat record says otherwise; check this|contradicted"), (255, 123, 114)),
    (re.compile(r"_\([^)]*\)_"), (227, 179, 65)),
    (re.compile(r"\((?:read from a\d+ via [^)]*|blocking[^)]*)\)"), (227, 179, 65)),
    (re.compile(r"^#{1,3} .*|^<\/?task_state.*"), (121, 192, 255)),
    (re.compile(r"^(Transfer report|checked|  protected items kept|  left out|  a\d+ ).*"), (227, 179, 65)),
    (re.compile(r"^(->|<-) .*"), (165, 214, 255)),
]
TOP, LEFT, LINE_H = 20 + 30, 20 + 14, 18
ROWS = (640 - TOP - 10) // LINE_H
COLS = 138


# ----------------------------------------------------------------------------- drawing


def base_frame(caption: str, note: str = "") -> Image.Image:
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((20, 20, W - 20, 640), 10, fill=TERM_BG)
    d.rounded_rectangle((20, 20, W - 20, 48), 10, fill=BAR)
    d.rectangle((20, 38, W - 20, 48), fill=BAR)
    for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        d.ellipse((36 + i * 20, 29, 46 + i * 20, 39), fill=c)
    d.text((W // 2, 34), "demo@pcst: ~/work", font=F_SMALL, fill=(139, 148, 158), anchor="mm")
    _caption(d, caption, note)
    return im


def _caption(d: ImageDraw.ImageDraw, caption: str, note: str = "") -> None:
    lines = textwrap.wrap(caption, 100)
    y = 668 if len(lines) == 1 else 656
    for line in lines[:2]:
        d.text((W // 2, y), line, font=F_CAP, fill=(240, 246, 252), anchor="mm")
        y += 26
    if note:
        d.text((W - 24, 706), note, font=ImageFont.truetype(SANS, 12), fill=(139, 148, 158), anchor="rm")


def draw_line(d: ImageDraw.ImageDraw, x: int, y: int, text: str, kind: str) -> None:
    if kind == "prompt":
        p = "~/work $ "
        d.text((x, y), p, font=F_MONO, fill=PROMPT)
        d.text((x + F_MONO.getlength(p), y), text, font=F_MONO, fill=CMD)
        return
    spans = [(0, len(text), FG)]
    for pat, colour in STYLES:
        for m in pat.finditer(text):
            spans = _paint(spans, m.start(), m.end(), colour)
    for a, b, colour in spans:
        if a < b:
            d.text((x + F_MONO.getlength(text[:a]), y), text[a:b], font=F_MONO, fill=colour)


def _paint(spans, a, b, colour):
    out = []
    for s, e, c in spans:
        if e <= a or s >= b:
            out.append((s, e, c))
            continue
        if s < a:
            out.append((s, a, c))
        out.append((max(s, a), min(e, b), colour))
        if e > b:
            out.append((b, e, c))
    return out


def term_frame(buffer: list[tuple[str, str]], caption: str, cursor: bool = False) -> Image.Image:
    im = base_frame(caption)
    d = ImageDraw.Draw(im)
    rows = buffer[-ROWS:]
    for i, (kind, text) in enumerate(rows):
        draw_line(d, LEFT, TOP + i * LINE_H, text, kind)
    if cursor and rows:
        kind, text = rows[-1]
        x = LEFT + F_MONO.getlength(("~/work $ " if kind == "prompt" else "") + text)
        y = TOP + (len(rows) - 1) * LINE_H
        d.rectangle((x + 1, y + 2, x + 8, y + 16), fill=CMD)
    return im


def card(title: str, lines: list[str], small: str = "") -> Image.Image:
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.text((W // 2, 250), title, font=ImageFont.truetype(SANS_BOLD, 54), fill=(240, 246, 252), anchor="mm")
    y = 330
    for line in lines:
        for part in textwrap.wrap(line, 72):
            d.text((W // 2, y), part, font=ImageFont.truetype(SANS, 25), fill=(201, 209, 217), anchor="mm")
            y += 36
        y += 8
    if small:
        d.text((W // 2, 660), small, font=F_SMALL, fill=(139, 148, 158), anchor="mm")
    return im


def ui_frame(png: Path, caption: str) -> Image.Image:
    shot = Image.open(png).convert("RGB")
    shot.thumbnail((W - 40, 600))
    im = Image.new("RGB", (W, H), BG)
    x = (W - shot.width) // 2
    im.paste(shot, (x, 24))
    d = ImageDraw.Draw(im)
    d.rectangle((x - 1, 23, x + shot.width, 24 + shot.height), outline=(60, 64, 72))
    _caption(d, caption, "Web UI frames: the running page's DOM, rendered without a browser")
    return im


# ----------------------------------------------------------------------------- recording


class Recorder:
    def __init__(self, out: Path) -> None:
        self.ff = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
             "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "24", "-preset", "slow", "-movflags", "+faststart",
             str(out)], stdin=subprocess.PIPE)
        self.frames = 0

    def hold(self, im: Image.Image, seconds: float) -> None:
        raw = im.tobytes()
        for _ in range(max(1, round(seconds * FPS))):
            self.ff.stdin.write(raw)
            self.frames += 1

    def close(self) -> None:
        self.ff.stdin.close()
        self.ff.wait()


def wrap_output(text: str) -> list[tuple[str, str]]:
    rows = []
    for line in text.rstrip("\n").splitlines():
        line = line.expandtabs(4)
        while len(line) > COLS:
            rows.append(("out", line[:COLS]))
            line = "  " + line[COLS:]
        rows.append(("out", line))
    return rows


def run(cmd: str, env: dict, cwd: Path) -> str:
    p = subprocess.run(cmd, shell=True, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                       timeout=600)
    return p.stdout


def scene(rec: Recorder, commands: list[str], caption: str, env: dict, cwd: Path, hold: float | None = None) -> None:
    buffer: list[tuple[str, str]] = []
    for cmd in commands:
        typed = ""
        for ch in cmd:  # type at about 32 characters a second
            typed += ch
            if len(typed) % 2 == 0:
                rec.hold(term_frame(buffer + [("prompt", typed)], caption, cursor=True), 1 / FPS)
        rec.hold(term_frame(buffer + [("prompt", cmd)], caption, cursor=True), 0.35)
        out = run(cmd, env, cwd)
        buffer.append(("prompt", cmd))
        rows = wrap_output(out)
        step = max(2, len(rows) // 12)
        for i in range(0, len(rows), step):
            rec.hold(term_frame(buffer + rows[: i + step], caption), 1 / FPS)
        buffer += rows
        rec.hold(term_frame(buffer, caption), 0.6)
    n = sum(1 for k, _ in buffer if k == "out")
    rec.hold(term_frame(buffer + [("prompt", "")], caption, cursor=True), hold or min(7.0, max(3.0, 2.2 + 0.06 * n)))


# ----------------------------------------------------------------------------- web UI frames


PRINT_CSS = """
@page { size: 1280px 720px; margin: 0 }
html, body { width: 1280px; height: 720px; overflow: hidden; }
header { display: block; height: 48px; position: relative; }
header h1, header .v { display: inline-block; margin-right: 10px; line-height: 28px; }
header input { position: absolute; right: 175px; top: 10px; width: 240px; }
header button.primary { position: absolute; right: 16px; top: 9px; padding: 6px 12px; }
button { line-height: 1.25 !important; height: auto !important; }
main { display: block !important; height: 671px !important; position: relative; }
aside { position: absolute; left: 0; top: 0; width: 260px; height: 671px; overflow: hidden !important; }
section { position: absolute; left: 260px; top: 0; width: 620px; height: 671px; overflow: hidden !important; }
.right { position: absolute; left: 880px; top: 0; width: 400px; height: 671px; overflow: hidden !important; }
.item { display: table !important; width: 100%; table-layout: fixed; }
.item > .id { display: table-cell; width: 34px; }
.item > .body { display: table-cell; }
.item > .acts { display: table-cell; width: 150px; text-align: right; opacity: 1 !important; vertical-align: top; }
.item .acts select { width: 82px; font-size: 11px; }
.row { display: block; }
.row > * { display: inline-block; vertical-align: middle; margin-right: 6px; }
pre.handoff { max-height: 440px; overflow: hidden; }
h3 { display: block !important; }
h3 > button { float: right; }
"""


def ui_snapshots(env: dict, work: Path, pcst: str, sessions: list[str]) -> list[Path]:
    import weasyprint

    out = work / "ui"
    out.mkdir()
    port = "8799"
    server = subprocess.Popen([pcst, "ui", "--port", port, "--no-browser"], env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    try:
        time.sleep(2)
        subprocess.run(["node", str(ROOT / "scripts/video/ui_snapshots.js"), f"http://localhost:{port}/", str(out), *sessions],
                       check=True, env=env)
    finally:
        server.terminate()
        server.wait()
    css = weasyprint.CSS(string=PRINT_CSS)
    pngs = []
    for html in sorted(out.glob("*.html")):
        pdf = html.with_suffix(".pdf")
        weasyprint.HTML(str(html), base_url=f"http://localhost:{port}/").write_pdf(str(pdf), stylesheets=[css])
        subprocess.run(["pdftoppm", "-png", "-r", "96", "-singlefile", str(pdf), str(html.with_suffix(""))], check=True)
        pngs.append(html.with_suffix(".png"))
    return pngs


# ----------------------------------------------------------------------------- the script


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--local", action="store_true", help="install pcst from this checkout instead of GitHub")
    ap.add_argument("--out", default=str(ROOT / "docs/assets"))
    a = ap.parse_args()
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    home = Path(tempfile.mkdtemp(prefix="pcst-demo-"))
    work = home / "work"
    work.mkdir()
    subprocess.run([sys.executable, str(ROOT / "scripts/make_video_export.py")], check=True, stdout=subprocess.DEVNULL)
    shutil.copy(ROOT / "demo/acme-chatgpt-export.zip", work)
    shutil.copy(ROOT / "scripts/video/mcp_client.py", work)
    subprocess.run([sys.executable, "-m", "venv", str(home / ".venv")], check=True)
    venv_bin = home / ".venv/bin"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PCST_", "VIRTUAL_ENV", "PYTHON"))}
    env.update({"HOME": str(home), "PATH": f"{venv_bin}:/usr/local/bin:/usr/bin:/bin", "PYTHONUNBUFFERED": "1",
                "COLUMNS": str(COLS), "TERM": "dumb", "LANG": "C.UTF-8"})
    source = f'"{ROOT}[media]"' if a.local else f'"pcst[media] @ git+{REPO_URL}"'

    mp4 = out_dir / "pcst-demo.mp4"
    rec = Recorder(mp4)
    rec.hold(card("PCST", ["Carry a task between AI chats without losing the plot"],
                  "Every screen in this video is real output from pcst, recorded by scripts/video/demo_video.py"), 4)
    rec.hold(card("Why not just ask the model?", [
        "Asking model A to summarize its own chat for model B is fragile:",
        "it drops exact limits, can't see what it truncated, restates changed decisions, invents, and repeats secrets.",
        "PCST works from the chat app's export instead, and checks any self-report against it."]), 7)

    scene(rec, [f"pip install -q {source}", "pcst --version"],
          "Install from GitHub, with the extra that reads PDFs (pipx works the same way).", env, work, hold=2.5)
    scene(rec, ["pcst init"], "pcst init looks for an API key or Ollama. With neither, it works offline with rules.", env, work)
    scene(rec, ["pcst capture acme-chatgpt-export.zip --list"],
          "A ChatGPT export (sample conversations, real export format) with a PDF spec the user uploaded.", env, work)
    scene(rec, ["pcst capture acme-chatgpt-export.zip --pick acme --session acme-sync"],
          "Typed items with provenance: c1 to c3 were read out of the PDF (from a1). Protected items are never dropped.",
          env, work, hold=7)
    scene(rec, ["pcst edit acme-sync rm c4", 'pcst edit acme-sync add constraint "Stay under 100 requests per minute per key"'],
          "The rules misfiled a blocker as a rule and missed the rate limit. Fix it: your edits outrank extraction.", env, work)
    scene(rec, ["pcst handoff acme-sync --to claude -b 300 --report"],
          "A handoff for Claude in 300 tokens. Protected items always stay; the report shows what was cut and how the PDF travelled.",
          env, work, hold=7)
    scene(rec, ["pcst handoff acme-sync --to chatgpt -b 0 | grep ACME_API_KEY"],
          "The API key pasted into the chat is scrubbed, in storage and in every handoff.", env, work)
    scene(rec, ["pcst connect claude-desktop"],
          "Connect to Claude Desktop, Claude Code, Cursor, VS Code or Windsurf. --write edits the config for you.", env, work)
    scene(rec, ["python mcp_client.py"],
          "Real MCP traffic: a model saves the task from its own account of the chat. One number is wrong (500; the spec says 100).",
          env, work, hold=7)
    scene(rec, ["pcst capture acme-chatgpt-export.zip --pick acme --session acme-from-claude --quiet",
                'pcst state acme-from-claude | grep -E "otherwise|found in"'],
          "Capture the export into that session: every self-reported item is checked against the record. The wrong number is caught.",
          env, work, hold=7)

    pngs = ui_snapshots(env, home, str(venv_bin / "pcst"),
                        ["acme-sync", "acme-from-claude"])
    captions = ["pcst ui: the same sessions in your browser, served on localhost.",
                "The info button shows where each item came from: turn, extractor, confidence, sentence, and source file.",
                "Pick a target and a budget, then copy the handoff.",
                "Items a model reported about itself are badged: checked, not in the chat record, or contradicted."]
    for png, cap in zip(pngs, captions):
        rec.hold(ui_frame(png, cap), 4.5)

    rec.hold(card("PCST", [f"pipx install git+{REPO_URL}", "pcst init  ·  pcst demo  ·  pcst ui"],
                  REPO_URL.replace("https://", "")), 5)
    rec.close()
    seconds = rec.frames / FPS

    gif = out_dir / "pcst-demo.gif"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(mp4), "-vf",
                    "fps=5,scale=880:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=64:stats_mode=diff[p];"
                    "[b][p]paletteuse=dither=none:diff_mode=rectangle", str(gif)], check=True)
    print(f"{mp4} ({seconds:.0f} s, {mp4.stat().st_size / 1e6:.1f} MB)")
    print(f"{gif} ({gif.stat().st_size / 1e6:.1f} MB)")
    shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    main()
