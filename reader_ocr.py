"""Local PDF text recovery. Recognition outputs are ranked, never fabricated."""
from collections import defaultdict
import csv
from dataclasses import dataclass
from functools import lru_cache
import io
from math import log1p
import re
import shutil
import statistics
import subprocess
import time
import unicodedata

from PIL import Image, ImageChops, ImageFilter, ImageOps

WORDS = re.compile(r"[^\W\d_]+", re.UNICODE)
PAGE_LABEL = re.compile(r"(?:[\s\-–—]*(?:(?:стр\.?|page|p\.)\s*)?\d+[\s\-–—]*)", re.I)


@dataclass(frozen=True)
class Text:
    value: str = ""
    method: str = "layer"
    confidence: float | None = None

    @property
    def ocr(self):
        return self.method != "layer"

    def metrics(self):
        chars = [char for char in self.value if not char.isspace()]
        length = len(chars)
        letters = sum(char.isalpha() for char in chars)
        digits = sum(char.isdecimal() for char in chars)
        bad = sum(char in "\ufffd□■" or unicodedata.category(char) in ("Cn", "Co", "Cc", "Cs") for char in chars)
        words = WORDS.findall(self.value)
        fragments = sum(len(word) == 1 for word in words) / max(len(words), 1)
        return letters, digits, bad / max(length, 1), fragments

    def readable(self):
        if not self.value.strip() or PAGE_LABEL.fullmatch(self.value):
            return False
        letters, digits, bad, fragments = self.metrics()
        if bad > .18 or letters+digits < 2:
            return False
        if self.confidence is not None and self.confidence < 26:
            return False
        if fragments > .8 and digits == 0 and letters >= 8:
            return False
        distinct = {char.casefold() for char in self.value if char.isalnum()}
        if letters+digits >= 12 and len(distinct) < 4:
            return False
        return bool(letters or digits >= 3)

    def complete(self):
        letters, _, bad, fragments = self.metrics()
        return (self.readable() and letters >= 35 and bad < .035 and fragments < .65
                and (self.confidence is None or self.confidence >= 66))

    def rank(self):
        if not self.readable():
            return 0
        letters, digits, bad, fragments = self.metrics()
        confidence = self.confidence if self.confidence is not None else (83 if self.ocr else 98)
        return log1p(letters+digits*.6)*(0.35+confidence/100)*(1-bad*2)*(1-fragments*.24)


def prefer(*options):
    return max(options, key=lambda option: option.rank(), default=Text())


@lru_cache(maxsize=4)
def installed_languages(executable):
    out = subprocess.run([executable, "--list-langs"], capture_output=True, timeout=7, check=True).stdout
    return frozenset(out.decode("utf-8", errors="replace").splitlines())


def tesseract_config():
    executable = shutil.which("tesseract")
    if executable:
        try:
            available = installed_languages(executable)
            languages = "+".join(language for language in ("rus", "eng") if language in available)
            if languages:
                return executable, languages, "osd" in available
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return None


def grayscale(image):
    gray = image.convert("L")
    width, height = gray.size
    border = max(1, min(width, height)//24)
    edges = [gray.crop(box).resize((1, 1)).getpixel((0, 0)) for box in (
        (0, 0, width, border), (0, height-border, width, height),
        (0, 0, border, height), (width-border, 0, width, height),
    )]
    middle = statistics.median(gray.resize((9,9),Image.Resampling.BOX).tobytes())
    return ImageOps.invert(gray) if statistics.median(edges)<113 or middle<96 else gray


def straighten(image):
    preview = image.copy()
    preview.thumbnail((420, 520))
    if min(preview.size) < 70:
        return image

    def score(angle):
        rotated = preview.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=255)
        w,h = rotated.size
        middle = rotated.crop((w//8,h//10,7*w//8,9*h//10))
        rows = middle.resize((1,middle.height),Image.Resampling.BOX).tobytes()
        return sum((a-b)**2 for a,b in zip(rows,rows[1:]))

    angles = (0, -1.5, 1.5, -3, 3, -5, 5, -8, 8, -12, 12)
    values = {angle:score(angle) for angle in angles}
    best = max(angles, key=values.get)
    if not best or values[best] < 1.13*values[0]:
        return image
    return image.rotate(best, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)


def enhance(gray):
    contrast = ImageOps.autocontrast(gray, cutoff=1)
    straight = straighten(contrast)
    # Subtract a local background to handle shadows and yellowed paper.
    radius = max(7, min(straight.size)//65)
    background = straight.filter(ImageFilter.BoxBlur(radius))
    flattened = ImageChops.subtract(straight, background, offset=128)
    binary = flattened.point([0]*118+[255]*138)
    return straight, binary


def parse_tsv(output):
    paragraphs = defaultdict(lambda: defaultdict(list))
    weighted = count = 0
    table = csv.DictReader(io.StringIO(output), delimiter="\t", quoting=csv.QUOTE_NONE)
    for row in table:
        if row.get("level") != "5" or not row.get("text", "").strip():
            continue
        token = row["text"].strip()
        try:
            confidence = float(row["conf"])
        except (KeyError, TypeError, ValueError):
            continue
        if not 0 <= confidence <= 100:
            continue
        paragraphs[row.get("block_num"),row.get("par_num")][row.get("line_num")].append(token)
        weight = len(token)
        weighted += confidence*weight
        count += weight
    text = "\n\n".join("\n".join(" ".join(line) for line in lines.values()) for lines in paragraphs.values())
    return Text(text,"tesseract",weighted/count if count else 0)


def run_tesseract(executable, image, flags, deadline):
    remaining = deadline-time.monotonic()
    if remaining < 1:
        return ""
    data = io.BytesIO()
    image.save(data, format="PNG")
    try:
        job = subprocess.run([executable,"stdin","stdout",*flags], input=data.getvalue(),
                             capture_output=True, timeout=min(8,remaining), check=True)
        return job.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ""


def recover(image, config, initial=Text(), *, budget=34):
    """Try progressively more expensive preparations when preceding results are weak."""
    executable, languages, osd = config
    deadline = time.monotonic()+budget
    best = initial
    gray = grayscale(image)
    low, high = gray.getextrema()
    if high-low <= 3:
        return best

    def attempt(source, mode):
        nonlocal best
        output = run_tesseract(executable,source,["-l",languages,"--psm",str(mode),"tsv"],deadline)
        candidate = parse_tsv(output)
        best = prefer(best,candidate)
        return candidate.complete() and (candidate.confidence or 0) >= 79

    if attempt(gray,3):
        return best
    contrast, binary = enhance(gray)
    if attempt(contrast,3) or attempt(binary,6):
        return best
    if not best.complete():
        orientation = run_tesseract(executable,contrast,["-l","osd","--psm","0"],deadline) if osd else ""
        angle = re.search(r"(?m)^Rotate:\s*(90|180|270)\s*$",orientation)
        turns = ([int(angle[1])] if angle else [])+[90,270,180]
        for turn in dict.fromkeys(turns):
            rotated = contrast.rotate(-turn,expand=True,fillcolor=255)
            if attempt(rotated,3):
                return best
    attempt(binary,11)
    return best
