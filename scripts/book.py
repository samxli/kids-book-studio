#!/usr/bin/env python3
"""Kids Book Studio CLI: one manifest (book.json) in, review pages and an EPUB out.

Run from the workspace root. <book> is a slug under books/ or a path to a book folder.

  python3 scripts/book.py new <slug> [--title "..."]    scaffold books/<slug> from templates
  python3 scripts/book.py status <book>                  pages, statuses and where each image came from
  python3 scripts/book.py check <book> [--final]         validate manifest, images and reading level
  python3 scripts/book.py prompts <book>                 write prompts.md for any image tool
  python3 scripts/book.py prompt-pack <book> [targets]   package unfinished or selected illustrations
  python3 scripts/book.py ingest <book>                  attach images dropped into <book>/incoming/
  python3 scripts/book.py pick <book> <target> <n|path>  choose another candidate image (target: p03, cover)
  python3 scripts/book.py preview <book> [--open]        write review/round-NN/index.html
  python3 scripts/book.py next-round <book> [-m note]    snapshot this round, start the next
  python3 scripts/book.py restore <book> <rNN>           roll back to a saved round
  python3 scripts/book.py epub <book> [--compress]       build dist/<slug>.epub and run EPUBCheck

Draft images are generated with scripts/gen_image.py. Illustrations are raster
(PNG, JPEG or WebP), never SVG. Standard library only; --compress uses Pillow if
installed, otherwise macOS `sips`.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import html
import json
import math
import re
import shutil
import subprocess
import sys
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "templates"

PAGE_STATUSES = ["todo", "draft", "needs_redraw", "needs_text", "approved"]
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
FONT_TYPES = {".ttf": "font/ttf", ".otf": "font/otf", ".woff": "font/woff", ".woff2": "font/woff2"}

# Dolch pre-primer + primer sight words (kindergarten range).
SIGHT_WORDS = set("""
a and away big blue can come down find for funny go help here i in is it jump little look
make me my not one play red run said see the three to two up we where yellow you
all am are at ate be black brown but came did do eat four get good have he into like must
new no now on our out please pretty ran ride saw say she so soon that there they this too
under want was well went what white who will with yes
""".split())

ONSET = r"(?:sh|ch|th|wh|bl|br|cl|cr|dr|fl|fr|gl|gr|pl|pr|sl|sm|sn|sp|st|sw|tr|tw|sk|[bcdfghjklmnpqrstvwyz])?"
CODA = r"(?:ck|ll|ss|ff|zz|sh|ch|th|ng|nk|nd|nt|mp|st|sk|lt|lk|ft|pt|[bcdfgklmnprtvxz])"
DECODABLE = re.compile(rf"^{ONSET}[aeiou]{CODA}s?$")

LEVELS = {
    # max words per page, max words per sentence, flag words that are neither decodable nor sight words
    "early-reader": {"page": 15, "sentence": 8, "flag_words": True},
    "read-aloud": {"page": 60, "sentence": 16, "flag_words": False},
}


class BookError(Exception):
    pass


# ---------------------------------------------------------------- basics

def book_dir(arg: str) -> Path:
    p = Path(arg)
    if not (p / "book.json").exists():
        p = ROOT / "books" / arg
    if not (p / "book.json").exists():
        raise BookError(f"No book.json found for '{arg}' (looked in {arg} and books/{arg})")
    return p.resolve()


def load(bdir: Path) -> dict:
    try:
        return json.loads((bdir / "book.json").read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise BookError(f"book.json is not valid JSON: {e}") from e


def save(bdir: Path, book: dict) -> None:
    (bdir / "book.json").write_text(json.dumps(book, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def pages(book: dict) -> list[dict]:
    return sorted(book.get("pages", []), key=lambda p: p.get("n", 0))


def page_id(p: dict) -> str:
    return f"p{int(p['n']):02d}"


def viewport(book: dict) -> tuple[int, int]:
    vp = book.get("layout", {}).get("viewport", {})
    return int(vp.get("width", 1600)), int(vp.get("height", 1200))


def font_stack(book: dict) -> str:
    fam = book.get("style", {}).get("font", {}).get("family", "Andika")
    return f"'{fam}', 'Andika', 'Atkinson Hyperlegible Next', Verdana, serif"


def words_in(text: str) -> list[str]:
    return re.findall(r"[A-Za-z']+", text)


def sentences_in(text: str) -> list[str]:
    return [s for s in re.split(r"[.!?]+", text) if words_in(s)]


def resolve_target(book: dict, target: str) -> tuple[str, dict]:
    """'p03' / '3' / 'cover' / 'char:pip' -> (kind, dict in the manifest)."""
    t = target.lower()
    if t == "cover":
        return "cover", book.setdefault("cover", {})
    if t.startswith("char:"):
        cid = t[5:]
        for c in book.get("characters", []):
            if c["id"].lower() == cid:
                return "char", c
        raise BookError(f"No character '{cid}'")
    m = re.fullmatch(r"(?:p|page)?[-_ ]?(\d+)", t)
    if m:
        for p in book.get("pages", []):
            if int(p["n"]) == int(m.group(1)):
                return "page", p
    raise BookError(f"Unknown target '{target}' (use p03, cover or char:<id>)")


def image_size(path: Path) -> tuple[int, int] | None:
    """Width/height for PNG, JPEG or WebP without third-party packages."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:2] == b"\xff\xd8":
        i = 2
        while i < len(data) - 9:
            if data[i] != 0xFF:
                i += 1
                continue
            marker, seglen = data[i + 1], int.from_bytes(data[i + 2:i + 4], "big")
            if marker in (0xC0, 0xC1, 0xC2):
                return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
            i += 2 + seglen
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8X":
            return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
        if chunk == b"VP8 ":
            return int.from_bytes(data[26:28], "little") & 0x3FFF, int.from_bytes(data[28:30], "little") & 0x3FFF
        if chunk == b"VP8L":
            b = int.from_bytes(data[21:25], "little")
            return (b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1
    return None


# ---------------------------------------------------------------- prompts (shared with gen_image.py)

def aspect_ratio(book: dict) -> str:
    w, h = viewport(book)
    d = math.gcd(w, h)
    return f"{w // d}:{h // d}"


def prompt_for(book: dict, kind: str, item: dict) -> str:
    style = book.get("style", {})
    prefix = style.get("image_prompt_prefix") or style.get("art_style", "")
    chars = {c["id"]: c for c in book.get("characters", [])}
    w, h = viewport(book)
    if kind == "char":
        return (f"{prefix} Character reference sheet on a plain white background for {item['name']}: "
                f"{item.get('visual_prompt', '')} Show front view, side view and back view, full body, "
                f"evenly spaced, the same outfit and colors in every view. No words, letters or numbers.").strip()
    if item.get("image_prompt"):
        return item["image_prompt"]
    cast = " ".join(f"{chars[i]['name']} looks exactly like this: {chars[i].get('visual_prompt', '')}"
                    for i in item.get("characters", []) if i in chars)
    space = ("Keep the top quarter of the picture calm and light so the title can sit there."
             if kind == "cover" else
             f"Keep the {item.get('text_position', 'bottom')} quarter of the picture calm and light "
             f"so the story text can sit there.")
    return (f"{prefix} {item.get('illustration_brief', '')} {cast} "
            f"Landscape picture-book page, aspect ratio {aspect_ratio(book)} ({w}x{h}). {space} "
            f"No words, letters or numbers anywhere in the picture.").strip()


def reference_images(bdir: Path, book: dict, kind: str, item: dict) -> list[Path]:
    """Latest reference sheet for every character in the scene (pages and cover only)."""
    if kind == "char":
        return []
    chars = {c["id"]: c for c in book.get("characters", [])}
    refs = []
    for cid in item.get("characters", []):
        imgs = chars.get(cid, {}).get("reference_images", [])
        if imgs and (bdir / imgs[-1]).exists():
            refs.append(bdir / imgs[-1])
    return refs


def write_prompts(bdir: Path, book: dict) -> Path:
    lines = [f"# Image prompts: {book.get('title')}", "",
             "Paste a prompt into any image tool. Save the result into `incoming/`, named after its id "
             "(`p03.png`, `cover.png`, `pip.png` for a character sheet), then run "
             "`python3 scripts/book.py ingest <book>`.", "",
             "For page images, also attach the character reference sheets listed under each prompt "
             "so the characters stay consistent.", "", "## Characters", ""]
    for c in book.get("characters", []):
        lines += [f"### `{c['id']}`", "", "```", prompt_for(book, "char", c), "```", ""]
    cover = book.get("cover", {})
    lines += ["## Cover `cover`", "", "```", prompt_for(book, "cover", cover), "```"]
    lines += [f"References: {', '.join(r.name for r in reference_images(bdir, book, 'cover', cover)) or 'none yet'}", ""]
    lines += ["## Pages", ""]
    for p in pages(book):
        lines += [f"### `{page_id(p)}` — {p.get('text', '').strip()}", "", "```", prompt_for(book, "page", p), "```",
                  f"References: {', '.join(r.name for r in reference_images(bdir, book, 'page', p)) or 'none yet'}", ""]
    out = bdir / "prompts.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def current_reference(bdir: Path, character: dict) -> Path | None:
    images = character.get("reference_images", [])
    if images and character.get("reference_image_sources", {}).get(images[-1]) != "placeholder":
        path = bdir / images[-1]
        if path.is_file():
            return path
    return None


def write_prompt_pack(bdir: Path, book: dict, targets: list[str], note: str = "") -> Path:
    characters = {c["id"]: c for c in book.get("characters", [])}
    cover = book.get("cover", {})
    if not targets:
        targets = [f"char:{cid}" for cid, c in characters.items() if not current_reference(bdir, c)]
        for target, item in [("cover", cover), *((page_id(p), p) for p in pages(book))]:
            if (item.get("image_source") != "dropin"
                    and (item.get("illustration_brief") or item.get("image_prompt"))
                    and (not item.get("image") or not (bdir / item["image"]).is_file()
                         or item.get("image_source") == "placeholder" or item.get("status") == "needs_redraw")):
                targets.append(target)
    selected = {}
    for target in targets:
        kind, item = resolve_target(book, target)
        name = f"char-{item['id']}" if kind == "char" else page_id(item) if kind == "page" else "cover"
        if kind != "char" and not (item.get("illustration_brief") or item.get("image_prompt")):
            raise BookError(f"{target} needs an illustration brief before it can be exported")
        selected[name] = (kind, item)
    if not selected:
        raise BookError("No unfinished illustrations with prompts. Name targets to export them explicitly.")

    round_num = int(book.get("round", 1))
    w, h = viewport(book)
    lines = [f"# {book.get('title')} — illustration prompts for round {round_num}", "",
             "Generate still images with your preferred image tool, such as Gemini or Google Flow.",
             "Generate new character sheets first. Attach the listed references when generating each scene.",
             f"Aim for {aspect_ratio(book)} landscape ({w} × {h}) for the cover and pages.",
             "Keep all typography out of the artwork. The studio adds the book text separately.", "",
             f"Save each chosen result as PNG, JPEG or WebP in the `incoming/` folder of `{bdir.name}` "
             "using the filename under its prompt. Keep the actual image extension.",
             'Then tell the studio “I added the illustrations” to import and preview them.', ""]
    files = {}
    for name, (kind, item) in sorted(selected.items(), key=lambda entry: entry[1][0] != "char"):
        lines.extend([f"## {name}", "", f"Save as `{name}.png` (or use the actual image extension).", ""])
        if kind != "char":
            for cid in dict.fromkeys(item.get("characters", [])):
                sheet = f"char-{cid}"
                if sheet in selected:
                    lines.append(f"- Attach the new `{sheet}.png` for {cid} after generating it.")
                elif cid in characters and (path := current_reference(bdir, characters[cid])):
                    asset = f"references/{sheet}{path.suffix.lower()}"
                    files[asset] = path
                    lines.append(f"- Attach `{asset}` for {cid}.")
                else:
                    lines.append(f"- No reference sheet is available for {cid}. Use the character description "
                                 "in the prompt, or prepare the sheet first.")
            lines.append("")
        prompt = prompt_for(book, kind, item)
        if note:
            prompt += "\n\n" + note
        if kind != "char" and item.get("image_prompt"):
            prompt += "\n\nNo words, letters or numbers anywhere in the picture."
        lines.extend(["````text", prompt, "````", ""])

    folder = bdir / "review" / f"round-{round_num:02d}"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"prompt-pack-{uuid.uuid4().hex[:8]}.zip"
    with zipfile.ZipFile(out, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("prompts.md", "\n".join(lines))
        for name, path in files.items():
            archive.write(path, name)
    return out


# ---------------------------------------------------------------- attaching images

def attach_image(bdir: Path, book: dict, kind: str, item: dict, src: Path, source: str) -> tuple[str, str]:
    """Move an image into art/, make it current for its target, keep the old one as a candidate."""
    if src.suffix.lower() not in IMAGE_TYPES:
        raise BookError(f"{src.name}: illustrations must be PNG, JPEG or WebP")
    rnd = int(book.get("round", 1))
    if kind == "char":
        sub, stem = "characters", f"{item['id']}-ref"
    elif kind == "cover":
        sub, stem = "pages", "cover"
    else:
        sub, stem = "pages", page_id(item)
    dest_dir = bdir / "art" / sub
    dest_dir.mkdir(parents=True, exist_ok=True)
    k = 1
    dest = dest_dir / f"{stem}-r{rnd:02d}-{k}{src.suffix.lower()}"
    while dest.exists():
        k += 1
        dest = dest_dir / f"{stem}-r{rnd:02d}-{k}{src.suffix.lower()}"
    shutil.move(str(src), dest)
    rel = dest.relative_to(bdir).as_posix()
    note = ""
    if kind == "char":
        item.setdefault("reference_images", []).append(rel)
        item.setdefault("reference_image_sources", {})[rel] = source
        book.setdefault("workflow", {})["bible_approved"] = False
        return rel, note
    if item.get("image") and item["image"] != rel:
        item.setdefault("candidates", [])
        if item["image"] not in item["candidates"]:
            item["candidates"].append(item["image"])
        if item.get("image_source"):
            item.setdefault("candidate_sources", {})[item["image"]] = item["image_source"]
    item["image"] = rel
    item["image_source"] = source
    if kind == "page" and item.get("status") in ("approved", "needs_redraw", "todo"):
        item["status"] = "draft"
    w, h = viewport(book)
    size = image_size(dest)
    if size and abs(size[0] / size[1] - w / h) > 0.03:
        note = f" (image is {size[0]}x{size[1]}, page is {w}x{h}: edges will be cropped)"
    return rel, note


PAGE_RE = re.compile(r"^(?:p|page)[-_ ]?(\d+)(?:[-_ ].*)?$", re.I)
COVER_RE = re.compile(r"^cover(?:[-_ ].*)?$", re.I)


def _match_char(stem: str, chars: dict) -> dict | None:
    s = re.sub(r"^char[-_ ]", "", stem.lower())
    for cid in sorted(chars, key=len, reverse=True):
        if s == cid or re.match(rf"^{re.escape(cid)}[-_ ]", s):
            return chars[cid]
    return None


def ingest(bdir: Path, book: dict, source: str = "dropin") -> list[str]:
    inbox = bdir / "incoming"
    inbox.mkdir(exist_ok=True)
    files = sorted((f for f in inbox.iterdir() if f.is_file() and not f.name.startswith(".")),
                   key=lambda f: f.stat().st_mtime)
    by_page = {int(p["n"]): p for p in book.get("pages", [])}
    chars = {c["id"].lower(): c for c in book.get("characters", [])}
    report: list[str] = []
    changed = False
    for f in files:
        if f.suffix.lower() not in IMAGE_TYPES:
            report.append(f"skipped {f.name}: use PNG, JPEG or WebP")
            continue
        pm = PAGE_RE.match(f.stem)
        if pm and int(pm.group(1)) in by_page:
            kind, item, label = "page", by_page[int(pm.group(1))], f"page {int(pm.group(1))}"
        elif COVER_RE.match(f.stem):
            kind, item, label = "cover", book.setdefault("cover", {}), "cover"
        elif not pm and (c := _match_char(f.stem, chars)) is not None:
            kind, item, label = "char", c, f"character {c['id']} reference"
        else:
            report.append(f"skipped {f.name}: name it p03.png, cover.png or <character-id>.png")
            continue
        rel, note = attach_image(bdir, book, kind, item, f, source)
        report.append(f"{label} ← {rel}{note}")
        changed = True
    if changed:
        save(bdir, book)
    return report


def pick(bdir: Path, book: dict, target: str, choice: str) -> str:
    kind, item = resolve_target(book, target)
    if kind == "char":
        raise BookError("For characters, reorder reference_images in book.json (the last one is used)")
    cands = item.get("candidates", [])
    if choice.isdigit():
        i = int(choice)
        if not 1 <= i <= len(cands):
            raise BookError(f"{target} has {len(cands)} candidates; pick 1..{len(cands)}")
        new = cands[i - 1]
    else:
        new = choice
        if not (bdir / new).exists():
            raise BookError(f"No file {new}")
    if new == item.get("image"):
        return new
    sources = item.setdefault("candidate_sources", {})
    new_source = sources.pop(new, None)
    if item.get("image") and item.get("image_source"):
        sources[item["image"]] = item["image_source"]
    cands = [c for c in cands if c != new]
    if item.get("image"):
        cands.append(item["image"])
    item["candidates"], item["image"] = cands, new
    if new_source:
        item["image_source"] = new_source
    else:
        item.pop("image_source", None)
    if kind == "page":
        item["status"] = "draft"
    save(bdir, book)
    return new


# ---------------------------------------------------------------- checks

def readability(book: dict) -> dict[int, list[str]]:
    level = LEVELS.get(book.get("reading_level", "early-reader"), LEVELS["early-reader"])
    allowed = set(SIGHT_WORDS)
    allowed |= {w.lower() for w in book.get("phonics", {}).get("sight_words", [])}
    allowed |= {w.lower() for w in book.get("phonics", {}).get("extra_allowed", [])}
    for c in book.get("characters", []):
        allowed |= {w.lower() for w in words_in(c.get("name", ""))}
    out: dict[int, list[str]] = {}
    for p in pages(book):
        text = p.get("text", "")
        notes = []
        n_words = len(words_in(text))
        if n_words > level["page"]:
            notes.append(f"{n_words} words (limit {level['page']})")
        for s in sentences_in(text):
            if len(words_in(s)) > level["sentence"]:
                notes.append(f"long sentence ({len(words_in(s))} words): '{s.strip()}'")
        if level["flag_words"]:
            hard = sorted({w for w in (x.lower().strip("'") for x in words_in(text))
                           if w and w not in allowed and not DECODABLE.match(w)})
            if hard:
                notes.append("not decodable or sight word: " + ", ".join(hard))
        if notes:
            out[int(p["n"])] = notes
    return out


def check(bdir: Path, book: dict, *, final: bool = False) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    soft = errors if final else warnings
    for key in ("title", "author", "language", "identifier"):
        if not book.get(key):
            errors.append(f"book.json: '{key}' is empty")
    if book.get("reading_level") not in LEVELS:
        errors.append(f"reading_level must be one of {list(LEVELS)}")

    def check_image(rel: str | None, tag: str) -> None:
        if not rel or not (bdir / rel).exists():
            soft.append(f"{tag}: no image yet")
        elif Path(rel).suffix.lower() not in IMAGE_TYPES:
            errors.append(f"{tag}: {rel} is not PNG, JPEG or WebP")
        elif final and book.get("pages") and (bdir / rel).stat().st_size > 6_000_000:
            warnings.append(f"{tag}: {rel} is over 6 MB; build with --compress")

    char_ids = {c.get("id") for c in book.get("characters", [])}
    for c in book.get("characters", []):
        for k in ("id", "name", "visual_prompt"):
            if not c.get(k):
                errors.append(f"character {c.get('id', '?')}: '{k}' is empty")
        if c.get("sheet") and not (bdir / c["sheet"]).exists():
            warnings.append(f"character {c.get('id')}: sheet {c['sheet']} does not exist yet")
        if not c.get("reference_images"):
            warnings.append(f"character {c.get('id')}: no reference image yet (gen_image.py char:{c.get('id')})")
    cover = book.get("cover", {})
    check_image(cover.get("image"), "cover")
    if final and cover.get("image_source") == "placeholder":
        errors.append("cover: still a placeholder image")
    if cover.get("image") and not cover.get("alt"):
        errors.append("cover: alt text is empty")
    ps = pages(book)
    if not ps:
        soft.append("no pages yet")
    nums = [p.get("n") for p in ps]
    if nums != list(range(1, len(ps) + 1)):
        errors.append(f"page numbers must run 1..{len(ps)} with no gaps (found {nums})")
    for p in ps:
        tag = f"page {p.get('n')}"
        if p.get("status") not in PAGE_STATUSES:
            errors.append(f"{tag}: status must be one of {PAGE_STATUSES}")
        if not p.get("text", "").strip():
            errors.append(f"{tag}: text is empty")
        if not p.get("alt", "").strip():
            soft.append(f"{tag}: alt text is empty")
        check_image(p.get("image"), tag)
        if final and p.get("image_source") == "placeholder":
            errors.append(f"{tag}: still a placeholder image")
        for cid in p.get("characters", []):
            if cid not in char_ids:
                errors.append(f"{tag}: unknown character '{cid}'")
        if final and p.get("status") != "approved":
            errors.append(f"{tag}: status is '{p.get('status')}', not approved")
        if p.get("text_position", "bottom") not in ("bottom", "top"):
            errors.append(f"{tag}: text_position must be 'bottom' or 'top'")
    for n, notes in readability(book).items():
        for note in notes:
            warnings.append(f"page {n} reading level: {note}")
    if book.get("target_pages") and len(ps) != book["target_pages"]:
        warnings.append(f"{len(ps)} pages, target is {book['target_pages']}")
    return errors, warnings


# ---------------------------------------------------------------- preview

def data_uri(path: Path) -> str:
    mt = IMAGE_TYPES.get(path.suffix.lower(), "application/octet-stream")
    return f"data:{mt};base64," + base64.b64encode(path.read_bytes()).decode()


def overlay_css(book: dict, *, preview: bool = False) -> str:
    layout = book.get("layout", {})
    if layout.get("text_background") != "transparent":
        return ""
    shadow = "0 0 .09em #fffaf0, 0 .025em .13em #fffaf0"
    if layout.get("text_shadow") == "strong":
        # A tight cream edge stays visible where the wider blur fades into dark art.
        shadow = (".035em 0 .025em #fffaf0, -.035em 0 .025em #fffaf0, "
                  "0 .035em .025em #fffaf0, 0 -.035em .025em #fffaf0, " + shadow)
    css = f"""
.text, .ctitle, .ctitle span, .cover-title {{
  background: transparent; padding: 0; color: #42291e;
  text-shadow: {shadow};
}}
""" + """
.text { left: 5%; right: 5%; letter-spacing: .02em; word-spacing: .12em; }
.text, .text p { text-wrap: balance; }
.ctitle, .cover-title { top: 4%; left: 5%; right: 5%; line-height: 1.15; }
"""
    if layout.get("overlay_style") == "reader":
        w, _ = viewport(book)
        title_size = "7.7cqw" if preview else f"{w * .077:g}px"
        byline_size = "3.6cqw" if preview else f"{w * .036:g}px"
        css += f"""
.text, .ctitle, .cover-title {{
  left: 2%; right: 2%; color: #36261e;
  text-shadow: 0 0 .12em #fffaf1, 0 0 .25em white, 0 0 .4em white;
}}
.text, .text p {{ line-height: 1.4; letter-spacing: normal; word-spacing: normal; text-wrap: wrap; }}
.top .text, .t-top .text {{ top: 3.2%; }}
.ctitle, .cover-title {{ top: 5%; }}
.ctitle span, .cover-title h1 {{
  color: #583048; font: bold {title_size}/1.15 Georgia, serif;
}}
.ctitle small, .cover-title p {{ font: {byline_size}/1.4 {font_stack(book)}; }}
"""
    if preview:
        w, _ = viewport(book)
        size = layout.get("text_size_px", 64 if book.get("reading_level") == "early-reader" else 44)
        css += f"""
.grid {{ grid-template-columns: repeat(auto-fit, minmax(min(100%, 480px), 1fr)); }}
.frame {{ container-type: inline-size; }}
.text {{ font-size: {100 * size / w}cqw; }}
.ctitle span {{ display: block; font-weight: bold; }}
.ctitle small {{ display: block; margin-top: .15em; }}
"""
        if layout.get("overlay_style") != "reader":
            css += f".ctitle span {{ font-size: {150 * size / w}cqw; }}\n"
            css += f".ctitle small {{ font-size: {60 * size / w}cqw; }}\n"
    for page in pages(book):
        if "text_size_px" in page:
            px = int(page["text_size_px"])
            selector = f"#{page_id(page)} .text"
            css += f"{selector} {{ left: 3%; right: 3%; bottom: 1.5%; }}\n" if page.get("text_position") == "bottom" else ""
            if preview:
                css += f"{selector} {{ font-size: {100 * px / w}cqw; }}\n"
            else:
                css += f"{selector} p {{ font-size: {px}px; }}\n"
    return css


def preview(bdir: Path, book: dict) -> Path:
    flags = readability(book)
    rnd = int(book.get("round", 1))
    out = bdir / "review" / f"round-{rnd:02d}" / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    w, h = viewport(book)
    esc = html.escape

    def img(rel: str | None, alt: str, cls: str = "") -> str:
        if rel and (bdir / rel).exists():
            return f'<img class="{cls}" src="{data_uri(bdir / rel)}" alt="{esc(alt)}" title="{esc(rel)}">'
        return '<div class="missing">no image yet</div>'

    def candidates(item: dict) -> str:
        c = item.get("candidates", [])
        if not c:
            return ""
        thumbs = "".join(f'<figure>{img(r, "", "thumb")}<figcaption>{i}</figcaption></figure>'
                         for i, r in enumerate(c, 1) if (bdir / r).exists())
        return f'<details class="cands"><summary>{len(c)} other candidate(s)</summary><div class="row">{thumbs}</div></details>'

    chars = "".join(
        f'<figure class="char">{img((c.get("reference_images") or [None])[-1], c.get("name", ""))}'
        f'<figcaption><b>{esc(c.get("name", ""))}</b> · <code>{esc(c["id"])}</code><br>'
        f'{esc(", ".join(c.get("locked_traits", [])))}</figcaption></figure>'
        for c in book.get("characters", []))
    cards = []
    for p in pages(book):
        n = int(p["n"])
        flag = "".join(f"<li>{esc(f)}</li>" for f in flags.get(n, []))
        src = {"dropin": "your image", "generated": "generated draft", "placeholder": "placeholder"}.get(
            p.get("image_source", ""), "")
        cards.append(f"""
<article class="page s-{esc(p.get('status', 'todo'))}" id="{page_id(p)}">
  <div class="frame t-{esc(p.get('text_position', 'bottom'))}">{img(p.get('image'), p.get('alt', ''))}
    <p class="text">{esc(p.get('text', '')).replace(chr(10), '<br>')}</p></div>
  <div class="meta"><span class="num">{page_id(p)}</span><span class="badge">{esc(p.get('status', 'todo'))}</span>
    <span class="src">{src}</span>
    <details><summary>Brief and alt text</summary><p><b>Brief:</b> {esc(p.get('illustration_brief', ''))}</p>
    <p><b>Alt:</b> {esc(p.get('alt', ''))}</p></details>
    {candidates(p)}
    {f'<ul class="flags">{flag}</ul>' if flag else ''}</div>
</article>""")
    cover = book.get("cover", {})
    cover_title = (f'<div class="ctitle"><span>{esc(book.get("title", ""))}</span></div>'
                   if cover.get("title_overlay", True) else "")
    extra_css = overlay_css(book, preview=True)
    if extra_css:
        font = book.get("style", {}).get("font", {})
        for fname in font.get("files", []):
            src = next((base / "assets" / "fonts" / fname for base in (bdir, ROOT)
                        if (base / "assets" / "fonts" / fname).is_file()), None)
            if src:
                weight = "bold" if "bold" in fname.lower() else "normal"
                extra_css += (f"@font-face {{font-family:'{font.get('family', 'Andika')}';"
                              f"font-weight:{weight};src:url({data_uri(src)})}}")
    if extra_css and cover_title:
        byline = book.get("subtitle") or "by " + book.get("author", "")
        cover_title = (f'<div class="ctitle"><span>{esc(book["title"])}</span>'
                       f'<small>{esc(byline)}</small></div>')
    doc = f"""<!DOCTYPE html><html lang="{esc(book.get('language', 'en'))}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(book.get('title', ''))} · round {rnd}</title>
<style>
:root{{--ink:#2a2530;--muted:#6b6470;--line:#e4dfe6;--bg:#fbf9f6}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}}
header{{padding:24px 20px 8px;max-width:1200px;margin:auto}} h1{{margin:0;font-size:26px}}
h2{{font-size:18px;margin:28px 0 12px}} .sub{{color:var(--muted)}}
main{{max-width:1200px;margin:auto;padding:0 20px 60px}}
.chars{{display:flex;gap:16px;flex-wrap:wrap}} .char{{margin:0;width:260px}}
.char img{{width:100%;background:#fff;border:1px solid var(--line);border-radius:10px}}
.char figcaption{{font-size:13px;color:var(--muted)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:20px}}
.frame{{position:relative;aspect-ratio:{w}/{h};background:#fff;border:1px solid var(--line);border-radius:10px;overflow:hidden}}
.frame img{{width:100%;height:100%;object-fit:cover;display:block}}
.text,.ctitle span{{font-family:{font_stack(book)}}}
.text{{position:absolute;left:4%;right:4%;margin:0;padding:.4em .7em;background:rgba(255,255,255,.9);border-radius:12px;
  font-size:clamp(16px,2.4vw,24px);line-height:1.35;text-align:center}}
.t-bottom .text{{bottom:4%}} .t-top .text{{top:4%}}
.ctitle{{position:absolute;top:6%;left:0;right:0;text-align:center}}
.ctitle span{{background:rgba(255,255,255,.85);padding:.2em .6em;border-radius:12px;font-size:28px}}
.missing{{display:grid;place-items:center;height:100%;color:var(--muted);background:repeating-linear-gradient(45deg,#f4f1f5 0 10px,#fff 10px 20px)}}
.meta{{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:8px 2px;font-size:14px}}
.num{{font-weight:600;font-family:ui-monospace,monospace}} .badge{{font-size:12px;padding:2px 8px;border-radius:99px;background:#eee}}
.s-approved .badge{{background:#dcefdc}} .s-needs_redraw .badge,.s-needs_text .badge{{background:#fde7d3}}
.src{{font-size:12px;color:var(--muted)}}
details{{flex-basis:100%;color:var(--muted)}} .flags{{flex-basis:100%;margin:0;color:#a2481b;font-size:13px}}
.row{{display:flex;gap:8px;flex-wrap:wrap}} .row figure{{margin:0;text-align:center;font-size:12px}}
.thumb{{width:140px;border-radius:6px;border:1px solid var(--line)}}
.cover{{max-width:480px}}
{extra_css}
</style></head><body>
<header><h1>{esc(book.get('title', ''))}</h1>
<div class="sub">by {esc(book.get('author', ''))} · round {rnd} · {len(pages(book))} pages · {esc(book.get('reading_level', ''))}</div></header>
<main>
<h2>Characters</h2><div class="chars">{chars or '<p class="sub">No characters yet.</p>'}</div>
<h2>Cover</h2><div class="cover"><div class="frame">{img(cover.get('image'), cover.get('alt', ''))}{cover_title}</div>{candidates(cover)}</div>
<h2>Pages</h2><div class="grid">{''.join(cards) or '<p class="sub">No pages yet.</p>'}</div>
</main></body></html>"""
    out.write_text(doc, encoding="utf-8")
    return out


# ---------------------------------------------------------------- rounds

SNAPSHOT_ITEMS = ["book.json", "brief.md", "bible"]  # art/ files are never overwritten, so manifests are enough


def next_round(bdir: Path, book: dict, note: str) -> int:
    rnd = int(book.get("round", 1))
    dest = bdir / "versions" / f"r{rnd:02d}"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for item in SNAPSHOT_ITEMS:
        src = bdir / item
        if src.is_dir():
            shutil.copytree(src, dest / item)
        elif src.exists():
            shutil.copy2(src, dest / item)
    book["round"] = rnd + 1
    book.setdefault("history", []).append(
        {"round": rnd + 1, "started": dt.datetime.now().isoformat(timespec="seconds"), "note": note})
    save(bdir, book)
    return rnd + 1


def restore(bdir: Path, tag: str) -> int:
    src = bdir / "versions" / tag
    if not src.exists():
        have = sorted(p.name for p in (bdir / "versions").glob("r*")) if (bdir / "versions").exists() else []
        raise BookError(f"No snapshot {tag}. Available: {', '.join(have) or 'none'}")
    current = load(bdir)
    next_round(bdir, current, f"auto-snapshot before restoring {tag}")
    for item in SNAPSHOT_ITEMS:
        target = bdir / item
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
        if (src / item).is_dir():
            shutil.copytree(src / item, target)
        elif (src / item).exists():
            shutil.copy2(src / item, target)
    restored = load(bdir)
    restored["round"] = current["round"]
    restored["history"] = current.get("history", []) + [
        {"round": current["round"], "started": dt.datetime.now().isoformat(timespec="seconds"),
         "note": f"restored from {tag}"}]
    save(bdir, restored)
    return current["round"]


# ---------------------------------------------------------------- EPUB

def _xhtml(lang: str, title: str, body: str, head_extra: str = "", body_attrs: str = "") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{lang}" lang="{lang}">
<head><meta charset="utf-8"/><title>{html.escape(title)}</title>{head_extra}</head>
<body{body_attrs}>{body}</body></html>
"""


def compress_to_jpeg(src: Path, dest: Path, width: int, height: int) -> Path:
    dest = dest.with_suffix(".jpg")
    try:
        from PIL import Image  # type: ignore
        with Image.open(src) as im:
            im = im.convert("RGB")
            im.thumbnail((width, height))
            im.save(dest, "JPEG", quality=85, optimize=True, progressive=True)
        return dest
    except ImportError:
        pass
    if shutil.which("sips"):
        subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "85", "-Z", str(max(width, height)),
                        str(src), "--out", str(dest)], check=True, capture_output=True)
        return dest
    raise BookError("--compress needs Pillow (pip install pillow) or macOS sips")


def build_epub(bdir: Path, book: dict, compress: bool) -> Path:
    errors, warnings = check(bdir, book, final=True)
    if errors:
        raise BookError("Fix these before building:\n  " + "\n  ".join(errors))
    for w_ in warnings:
        print("warning:", w_)
    w, h = viewport(book)
    lang = book.get("language", "en")
    esc = html.escape
    stage = bdir / "build" / "epub"
    if stage.exists():
        shutil.rmtree(stage)
    oebps = stage / "OEBPS"
    for d in ("images", "xhtml", "css", "fonts"):
        (oebps / d).mkdir(parents=True)

    items: list[tuple[str, str, str, str]] = []  # id, href, media-type, properties

    def add_image(rel: str, name: str) -> str:
        src = bdir / rel
        dest = oebps / "images" / (name + src.suffix.lower())
        if compress:
            dest = compress_to_jpeg(src, dest, w, h)
        else:
            shutil.copy2(src, dest)
        return dest.name

    font_cfg = book.get("style", {}).get("font", {})
    face_css = ""
    for fname in font_cfg.get("files", []):
        src = next((p for p in [bdir / "assets" / "fonts" / fname, ROOT / "assets" / "fonts" / fname] if p.exists()), None)
        if not src:
            print(f"warning: font {fname} not in assets/fonts; readers will use a fallback font")
            continue
        shutil.copy2(src, oebps / "fonts" / fname)
        items.append((f"font{len(items)}", f"fonts/{fname}", FONT_TYPES.get(src.suffix.lower(), "font/ttf"), ""))
        weight = "bold" if re.search(r"bold", fname, re.I) else "normal"
        style = "italic" if re.search(r"italic", fname, re.I) else "normal"
        face_css += (f"@font-face {{ font-family: '{font_cfg.get('family', 'Andika')}'; src: url(../fonts/{fname}); "
                     f"font-weight: {weight}; font-style: {style}; }}\n")

    size = book.get("layout", {}).get("text_size_px", 64 if book.get("reading_level") == "early-reader" else 44)
    css = f"""{face_css}
@page {{ margin: 0; }}
html, body {{ margin: 0; padding: 0; width: {w}px; height: {h}px; overflow: hidden; }}
body {{ position: relative; background: #ffffff; font-family: {font_stack(book)}; color: #222222; }}
.art {{ position: absolute; top: 0; left: 0; width: {w}px; height: {h}px; }}
.art img {{ width: {w}px; height: {h}px; object-fit: cover; display: block; }}
.text {{ position: absolute; left: {int(w * .05)}px; right: {int(w * .05)}px; padding: 0.35em 0.8em;
  background: rgba(255,255,255,0.9); border-radius: 28px; text-align: center; }}
.text p {{ margin: 0; font-size: {size}px; line-height: 1.35; letter-spacing: 0.02em; word-spacing: 0.12em; }}
.bottom .text {{ bottom: {int(h * .04)}px; }}
.top .text {{ top: {int(h * .04)}px; }}
.cover-title {{ position: absolute; left: {int(w * .1)}px; right: {int(w * .1)}px; top: {int(h * .05)}px;
  text-align: center; background: rgba(255,255,255,0.85); border-radius: 32px; padding: 0.3em 0.6em; }}
.cover-title h1 {{ margin: 0; font-size: {int(size * 1.5)}px; line-height: 1.15; }}
.cover-title p {{ margin: 0.15em 0 0; font-size: {int(size * 0.6)}px; }}
"""
    css += overlay_css(book)
    (oebps / "css" / "book.css").write_text(css, encoding="utf-8")
    items.append(("css", "css/book.css", "text/css", ""))
    head = (f'<meta name="viewport" content="width={w}, height={h}"/>'
            f'<link rel="stylesheet" type="text/css" href="../css/book.css"/>')
    spine: list[str] = []

    cover = book["cover"]
    cover_img = add_image(cover["image"], "cover")
    items.append(("cover-image", f"images/{cover_img}", IMAGE_TYPES[Path(cover_img).suffix], "cover-image"))
    overlay = ""
    if cover.get("title_overlay", True):
        overlay = (f'<div class="cover-title"><h1>{esc(book["title"])}</h1>'
                   f'<p>{esc(book.get("subtitle") or "by " + book["author"])}</p></div>')
    (oebps / "xhtml" / "cover.xhtml").write_text(_xhtml(
        lang, book["title"],
        f'<section epub:type="cover"><div class="art"><img src="../images/{cover_img}" alt="{esc(cover["alt"])}"/></div>'
        f'{overlay}</section>', head), encoding="utf-8")
    items.append(("cover", "xhtml/cover.xhtml", "application/xhtml+xml", ""))
    spine.append("cover")

    for p in pages(book):
        pid = page_id(p)
        img_name = add_image(p["image"], pid)
        items.append((f"img-{pid}", f"images/{img_name}", IMAGE_TYPES[Path(img_name).suffix], ""))
        paras = "".join(f"<p>{esc(line)}</p>" for line in p["text"].strip().split("\n") if line.strip())
        body = (f'<section id="{pid}" epub:type="bodymatter chapter" aria-label="Page {p["n"]}">'
                f'<span epub:type="pagebreak" role="doc-pagebreak" id="page-{p["n"]}" aria-label="{p["n"]}"></span>'
                f'<div class="art"><img src="../images/{img_name}" alt="{esc(p["alt"])}"/></div>'
                f'<div class="text">{paras}</div></section>')
        (oebps / "xhtml" / f"{pid}.xhtml").write_text(
            _xhtml(lang, f"{book['title']} – page {p['n']}", body, head, f' class="{p.get("text_position", "bottom")}"'),
            encoding="utf-8")
        items.append((pid, f"xhtml/{pid}.xhtml", "application/xhtml+xml", ""))
        spine.append(pid)

    toc = "".join(f'<li><a href="xhtml/{page_id(p)}.xhtml">Page {p["n"]}</a></li>' for p in pages(book))
    plist = "".join(f'<li><a href="xhtml/{page_id(p)}.xhtml#page-{p["n"]}">{p["n"]}</a></li>' for p in pages(book))
    first = page_id(pages(book)[0])
    nav = _xhtml(lang, book["title"], f"""
<nav epub:type="toc" id="toc"><h1>Contents</h1><ol><li><a href="xhtml/cover.xhtml">Cover</a></li>{toc}</ol></nav>
<nav epub:type="page-list" hidden=""><ol>{plist}</ol></nav>
<nav epub:type="landmarks" hidden=""><ol><li><a epub:type="cover" href="xhtml/cover.xhtml">Cover</a></li>
<li><a epub:type="bodymatter" href="xhtml/{first}.xhtml">Start of story</a></li></ol></nav>""")
    (oebps / "nav.xhtml").write_text(nav, encoding="utf-8")
    items.append(("nav", "nav.xhtml", "application/xhtml+xml", "nav"))

    modified = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    summary = book.get("accessibility_summary") or (
        "Fixed-layout picture book. The story text is real text that can be read aloud or by a screen reader, "
        "and every illustration has a text description.")
    manifest_xml = "\n    ".join(
        f'<item id="{i}" href="{href}" media-type="{mt}"' + (f' properties="{pr}"' if pr else "") + "/>"
        for i, href, mt, pr in items)
    spine_xml = "\n    ".join(f'<itemref idref="{s}"/>' for s in spine)
    extra = ""
    if book.get("illustrator"):
        extra += (f'\n    <dc:contributor id="ill">{esc(book["illustrator"])}</dc:contributor>'
                  f'\n    <meta refines="#ill" property="role" scheme="marc:relators">ill</meta>')
    for key in ("description", "publisher"):
        if book.get(key):
            extra += f'\n    <dc:{key}>{esc(book[key])}</dc:{key}>'
    opf = f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="{lang}"
         prefix="rendition: http://www.idpf.org/vocab/rendition/#">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="bookid">{esc(book['identifier'])}</dc:identifier>
    <dc:title>{esc(book['title'])}</dc:title>
    <dc:creator id="author">{esc(book['author'])}</dc:creator>
    <meta refines="#author" property="role" scheme="marc:relators">aut</meta>
    <dc:language>{esc(lang)}</dc:language>{extra}
    <meta property="dcterms:modified">{modified}</meta>
    <meta property="rendition:layout">pre-paginated</meta>
    <meta property="rendition:orientation">auto</meta>
    <meta property="rendition:spread">{esc(book.get('layout', {}).get('spread', 'none'))}</meta>
    <meta property="schema:accessMode">textual</meta>
    <meta property="schema:accessMode">visual</meta>
    <meta property="schema:accessModeSufficient">textual</meta>
    <meta property="schema:accessModeSufficient">textual,visual</meta>
    <meta property="schema:accessibilityFeature">alternativeText</meta>
    <meta property="schema:accessibilityFeature">readingOrder</meta>
    <meta property="schema:accessibilityFeature">printPageNumbers</meta>
    <meta property="schema:accessibilityFeature">tableOfContents</meta>
    <meta property="schema:accessibilityHazard">none</meta>
    <meta property="schema:accessibilitySummary">{esc(summary)}</meta>
    <meta name="cover" content="cover-image"/>
  </metadata>
  <manifest>
    {manifest_xml}
  </manifest>
  <spine>
    {spine_xml}
  </spine>
</package>
"""
    (oebps / "content.opf").write_text(opf, encoding="utf-8")
    (stage / "META-INF").mkdir()
    (stage / "META-INF" / "container.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        '</rootfiles></container>\n', encoding="utf-8")

    dist = bdir / "dist"
    dist.mkdir(exist_ok=True)
    out = dist / f"{bdir.name}.epub"
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for f in sorted(stage.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(stage).as_posix(), compress_type=zipfile.ZIP_DEFLATED)
    return out


def run_epubcheck(epub: Path) -> bool | None:
    cmd = None
    try:
        import epubcheck  # type: ignore  # pip install epubcheck (bundles the jar, needs Java)
        jar = Path(epubcheck.__file__).parent / "epubcheck.jar"
        if jar.exists() and shutil.which("java"):
            cmd = ["java", "-jar", str(jar), str(epub)]
    except ImportError:
        pass
    if not cmd and shutil.which("epubcheck"):
        cmd = ["epubcheck", str(epub)]
    if not cmd:
        print("EPUBCheck not found: `brew install epubcheck` to validate the file.")
        return None
    res = subprocess.run(cmd, capture_output=True, text=True)
    lines = [ln for ln in (res.stdout + res.stderr).splitlines() if not ln.startswith("Picked up ")]
    print("\n".join(lines).strip())
    print("EPUBCheck: passed" if res.returncode == 0 else "EPUBCheck: FAILED (see messages above)")
    return res.returncode == 0


# ---------------------------------------------------------------- commands

def cmd_new(args) -> None:
    slug = re.sub(r"[^a-z0-9-]+", "-", args.slug.lower()).strip("-")
    bdir = ROOT / "books" / slug
    if bdir.exists():
        raise BookError(f"books/{slug} already exists")
    for d in ("bible/characters", "art/characters", "art/pages", "incoming", "review", "versions", "dist"):
        (bdir / d).mkdir(parents=True, exist_ok=True)
    shutil.copy2(TEMPLATES / "brief.md", bdir / "brief.md")
    shutil.copy2(TEMPLATES / "style-guide.md", bdir / "bible" / "style-guide.md")
    book = json.loads((TEMPLATES / "book.json").read_text(encoding="utf-8"))
    book["title"] = args.title or slug.replace("-", " ").title()
    book["identifier"] = f"urn:uuid:{uuid.uuid4()}"
    book["history"] = [{"round": 1, "started": dt.datetime.now().isoformat(timespec="seconds"), "note": "created"}]
    save(bdir, book)
    print(f"Created books/{slug}. Next: fill in books/{slug}/brief.md, then run the bible flow.")


def cmd_check(args) -> None:
    bdir = book_dir(args.book)
    errors, warnings = check(bdir, load(bdir), final=args.final)
    for w_ in warnings:
        print("warning:", w_)
    for e in errors:
        print("ERROR:", e)
    print(f"{len(errors)} errors, {len(warnings)} warnings")
    if errors:
        sys.exit(1)


def cmd_preview(args) -> None:
    bdir = book_dir(args.book)
    out = preview(bdir, load(bdir))
    print(f"Preview: {out}")
    if args.open and sys.platform == "darwin":
        subprocess.run(["open", str(out)])


def cmd_next_round(args) -> None:
    bdir = book_dir(args.book)
    n = next_round(bdir, load(bdir), args.message or "")
    print(f"Saved round {n - 1} to versions/r{n - 1:02d}. Now on round {n}.")


def cmd_restore(args) -> None:
    bdir = book_dir(args.book)
    n = restore(bdir, args.tag)
    print(f"Restored {args.tag}. Now on round {n}.")


def cmd_epub(args) -> None:
    bdir = book_dir(args.book)
    out = build_epub(bdir, load(bdir), args.compress)
    print(f"Built {out} ({out.stat().st_size / 1e6:.1f} MB)")
    if not args.no_check and run_epubcheck(out) is False:
        sys.exit(1)


def cmd_status(args) -> None:
    bdir = book_dir(args.book)
    book = load(bdir)
    print(f"{book.get('title')} · round {book.get('round', 1)} · {book.get('reading_level')}")
    for c in book.get("characters", []):
        print(f"  char:{c['id']:<10} {len(c.get('reference_images', []))} reference image(s)")
    cover = book.get("cover", {})
    print(f"  cover          {cover.get('image_source', 'no image') if cover.get('image') else 'no image'}")
    counts: dict[str, int] = {}
    for p in pages(book):
        st = p.get("status", "todo")
        counts[st] = counts.get(st, 0) + 1
        src = p.get("image_source", "image") if p.get("image") and (bdir / p["image"]).exists() else "no image"
        print(f"  {page_id(p):<14} {st:<13} {src:<12} {p.get('text', '')[:50]}")
    print("  " + ", ".join(f"{v} {k}" for k, v in counts.items()))


def cmd_context(args) -> None:
    bdir = book_dir(args.book)
    book = load(bdir)
    workflow = book.get("workflow", {})
    story_pages = pages(book)
    cover = book.get("cover", {})
    characters = book.get("characters", [])
    written = sum(bool(p.get("text", "").strip()) for p in story_pages)
    approved = sum(p.get("status") == "approved" for p in story_pages)
    artwork = sum(bool(item.get("image") and item.get("image_source") != "placeholder"
                       and (bdir / item["image"]).is_file()) for item in [cover, *story_pages])
    references = sum(bool(c.get("reference_images") and
                          (bdir / c["reference_images"][-1]).is_file()) for c in characters)
    target = book.get("target_pages") or len(story_pages)
    epub = bdir / "dist" / f"{bdir.name}.epub"
    final_errors, _ = check(bdir, book, final=True)

    print(f'{book.get("title")} ({bdir.name}) · round {book.get("round", 1)}')
    approval_labels = {True: "approved", False: "awaiting approval", None: "not recorded"}
    for label in ("brief", "bible", "story"):
        print(f"{label.title()} approval: {approval_labels[workflow.get(label + '_approved')]}")
    print(f"Character references: {references}/{len(characters)}")
    print(f"Story text: {written}/{target} pages")
    print(f"Artwork with no placeholders: {artwork}/{len(story_pages) + 1} (includes cover)")
    print(f"Approved pages: {approved}/{len(story_pages)}")
    if epub.is_file():
        print(f"Existing EPUB: {epub}")
    round_folder = bdir / "review" / f"round-{int(book.get('round', 1)):02d}"
    latest_pack = max(round_folder.glob("prompt-pack-*.zip"), key=lambda path: path.stat().st_mtime,
                      default=None)
    if latest_pack:
        print(f"Latest prompt pack for this round: {latest_pack}")

    if not final_errors and all(workflow.get(key) is not False for key in
                                ("brief_approved", "bible_approved", "story_approved")):
        next_step = "Confirm whether the existing EPUB needs rebuilding." if epub.is_file() else "Build the EPUB (flow 06)."
    elif not book.get("description") and not story_pages and not characters:
        next_step = "Complete the brief (flow 01)."
    elif workflow.get("brief_approved") is False or (not characters and not story_pages
                                                    and workflow.get("brief_approved") is None):
        next_step = "Review the brief and get approval (flow 01)."
    elif (workflow.get("bible_approved") is not True and not story_pages
          and (not characters or references < len(characters))):
        next_step = "Prepare the bible and character references (flow 02)."
    elif workflow.get("bible_approved") is False or (not story_pages and workflow.get("bible_approved") is None):
        next_step = "Review the bible and get approval (flow 02)."
    elif not story_pages or written < len(story_pages):
        next_step = "Continue drafting the story (flow 03)."
    elif workflow.get("story_approved") is not True:
        next_step = "Review the draft and record story approval (flows 03 and 04)."
    elif artwork < len(story_pages) + 1 or approved < len(story_pages):
        next_step = "Finish the artwork and get page approval (flow 05)."
    else:
        next_step = "Resolve the final check errors before building (flow 06)."
    print(f"Suggested next step: {next_step}")
    if approved == len(story_pages) and story_pages and final_errors:
        print("Final check errors:")
        for error in final_errors:
            print(f"  {error}")


def cmd_prompts(args) -> None:
    bdir = book_dir(args.book)
    print(f"Wrote {write_prompts(bdir, load(bdir))}")


def cmd_prompt_pack(args) -> None:
    bdir = book_dir(args.book)
    print(f"Wrote {write_prompt_pack(bdir, load(bdir), args.targets, args.note)}")


def cmd_ingest(args) -> None:
    bdir = book_dir(args.book)
    report = ingest(bdir, load(bdir))
    print("\n".join(report) if report else f"Nothing to ingest: drop images into {bdir / 'incoming'}")


def cmd_pick(args) -> None:
    bdir = book_dir(args.book)
    print(f"{args.target} now uses {pick(bdir, load(bdir), args.target, args.choice)}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Kids Book Studio")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("new"); s.add_argument("slug"); s.add_argument("--title"); s.set_defaults(fn=cmd_new)
    s = sub.add_parser("status"); s.add_argument("book"); s.set_defaults(fn=cmd_status)
    s = sub.add_parser("context", help="show approvals, progress and the next step")
    s.add_argument("book"); s.set_defaults(fn=cmd_context)
    s = sub.add_parser("check"); s.add_argument("book"); s.add_argument("--final", action="store_true"); s.set_defaults(fn=cmd_check)
    s = sub.add_parser("prompts"); s.add_argument("book"); s.set_defaults(fn=cmd_prompts)
    s = sub.add_parser("prompt-pack", help="export prompts and references for external illustration")
    s.add_argument("book"); s.add_argument("targets", nargs="*"); s.add_argument("--note", default="")
    s.set_defaults(fn=cmd_prompt_pack)
    s = sub.add_parser("ingest"); s.add_argument("book"); s.set_defaults(fn=cmd_ingest)
    s = sub.add_parser("pick"); s.add_argument("book"); s.add_argument("target"); s.add_argument("choice"); s.set_defaults(fn=cmd_pick)
    s = sub.add_parser("preview"); s.add_argument("book"); s.add_argument("--open", action="store_true"); s.set_defaults(fn=cmd_preview)
    s = sub.add_parser("next-round"); s.add_argument("book"); s.add_argument("-m", "--message"); s.set_defaults(fn=cmd_next_round)
    s = sub.add_parser("restore"); s.add_argument("book"); s.add_argument("tag"); s.set_defaults(fn=cmd_restore)
    s = sub.add_parser("epub"); s.add_argument("book"); s.add_argument("--compress", action="store_true")
    s.add_argument("--no-check", action="store_true"); s.set_defaults(fn=cmd_epub)
    args = ap.parse_args()
    try:
        args.fn(args)
    except BookError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
