#!/usr/bin/env python3
"""Generate draft illustrations (PNG) for a book and attach them to book.json.

  python3 scripts/gen_image.py <book> char:pip cover p01 p02      specific targets
  python3 scripts/gen_image.py <book> --missing                   everything without an image yet
  python3 scripts/gen_image.py <book> --redraw                    pages marked needs_redraw
  options: --variants 3        several candidates per target (pick later with book.py pick)
           --note "..."        extra direction added to every prompt in this run
           --provider openai|gemini|placeholder   --model <id>   --dry-run

Characters are drawn first. Their latest reference sheet is sent with every page
that shows them, which is what keeps the characters looking the same.

Providers (set in book.json → image_gen, or override with flags / env):
  openai       needs OPENAI_API_KEY. Default model gpt-image-2.
  gemini       needs GEMINI_API_KEY (or GOOGLE_API_KEY). Default model gemini-3-pro-image.
  placeholder  offline cards that show the brief; needs Pillow. Good for testing the flow.
Model names change often: set image_gen.model in book.json or IMAGE_MODEL.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import book as bk  # noqa: E402

DEFAULT_MODELS = {"openai": "gpt-image-2", "gemini": "gemini-3-pro-image", "placeholder": "placeholder"}
GEMINI_RATIOS = ["1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9"]


class GenError(Exception):
    pass


class QuotaError(GenError):
    def __init__(self, message: str):
        super().__init__(message)
        self.images: list[bytes] = []


# ---------------------------------------------------------------- HTTP

def _request(req: urllib.request.Request, timeout: int = 360) -> dict:
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            quota_codes = ("insufficient_quota", "billing_hard_limit", "credit_balance",
                           "quota_exceeded", "insufficient_credits")
            if e.code == 402 or (e.code in (400, 403, 429) and any(code in body.lower() for code in quota_codes)):
                raise QuotaError(f"HTTP {e.code}: image generation credits or quota exhausted") from e
            if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                wait = 10 * (attempt + 1)
                print(f"  {e.code} from API, retrying in {wait}s")
                time.sleep(wait)
                continue
            if e.code == 429:
                raise QuotaError("HTTP 429: image generation rate limit persisted after retries") from e
            raise GenError(f"HTTP {e.code}: {body[:600]}") from e
        except urllib.error.URLError as e:
            if attempt < 2:
                time.sleep(5)
                continue
            raise GenError(f"Network error: {e.reason}") from e
    raise GenError("unreachable")


def _multipart(fields: list[tuple[str, str]], files: list[tuple[str, Path]]) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    out = bytearray()
    for name, value in fields:
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
    for name, path in files:
        mt = bk.IMAGE_TYPES.get(path.suffix.lower(), "application/octet-stream")
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{path.name}"\r\n'
                f'Content-Type: {mt}\r\n\r\n').encode()
        out += path.read_bytes() + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


# ---------------------------------------------------------------- providers

def openai_size(model: str, w: int, h: int, cfg: dict) -> str:
    if cfg.get("size"):
        return cfg["size"]
    if model.startswith("gpt-image-2"):
        # gpt-image-2 family: any size with sides divisible by 16, ratio within 1:3..3:1, up to 2560x1440 non-experimental.
        scale = min(1.0, (2560 * 1440 / (w * h)) ** 0.5)
        return f"{max(16, int(w * scale) // 16 * 16)}x{max(16, int(h * scale) // 16 * 16)}"
    return "1536x1024" if w > h * 1.1 else "1024x1536" if h > w * 1.1 else "1024x1024"


def gen_openai(prompt: str, refs: list[Path], n: int, model: str, cfg: dict, w: int, h: int) -> list[bytes]:
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise GenError("OPENAI_API_KEY is not set (export it in your shell or put it in .env)")
    size = openai_size(model, w, h, cfg)
    quality = cfg.get("quality", "medium")
    if refs:
        fields = [("model", model), ("prompt", prompt), ("size", size), ("quality", quality),
                  ("n", str(n)), ("output_format", "png")]
        body, ctype = _multipart(fields, [("image[]", r) for r in refs[:16]])
        req = urllib.request.Request("https://api.openai.com/v1/images/edits", data=body, method="POST",
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": ctype})
    else:
        payload = {"model": model, "prompt": prompt, "size": size, "quality": quality, "n": n, "output_format": "png"}
        req = urllib.request.Request("https://api.openai.com/v1/images/generations", method="POST",
                                     data=json.dumps(payload).encode(),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    res = _request(req)
    imgs = [base64.b64decode(d["b64_json"]) for d in res.get("data", []) if d.get("b64_json")]
    if not imgs:
        raise GenError(f"No image in response: {json.dumps(res)[:400]}")
    return imgs


def gen_gemini(prompt: str, refs: list[Path], n: int, model: str, cfg: dict, w: int, h: int) -> list[bytes]:
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise GenError("GEMINI_API_KEY is not set (export it in your shell or put it in .env)")
    ratio = cfg.get("aspect_ratio") or min(
        GEMINI_RATIOS, key=lambda r: abs(int(r.split(":")[0]) / int(r.split(":")[1]) - w / h))
    parts = [{"text": prompt}]
    for r in refs[:14]:
        parts.append({"inlineData": {"mimeType": bk.IMAGE_TYPES.get(r.suffix.lower(), "image/png"),
                                     "data": base64.b64encode(r.read_bytes()).decode()}})
    payload = {"contents": [{"role": "user", "parts": parts}],
               "generationConfig": {"responseModalities": ["TEXT", "IMAGE"],
                                    "imageConfig": {"aspectRatio": ratio, "imageSize": cfg.get("image_size", "2K")}}}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    out = []
    for _ in range(n):
        req = urllib.request.Request(url, method="POST", data=json.dumps(payload).encode(),
                                     headers={"x-goog-api-key": key, "Content-Type": "application/json"})
        try:
            res = _request(req)
        except QuotaError as error:
            error.images = out
            raise
        found = False
        for cand in res.get("candidates", []):
            for part in cand.get("content", {}).get("parts", []):
                data = (part.get("inlineData") or part.get("inline_data") or {}).get("data")
                if data:
                    out.append(base64.b64decode(data))
                    found = True
                    break
            if found:
                break
        if not found:
            raise GenError(f"No image in response: {json.dumps(res)[:400]}")
    return out


def gen_placeholder(prompt: str, refs: list[Path], n: int, model: str, cfg: dict, w: int, h: int,
                    label: str = "") -> list[bytes]:
    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore
    except ImportError as e:
        raise GenError("The placeholder provider needs Pillow: pip3 install pillow") from e
    import io
    import textwrap
    out = []
    for i in range(n):
        hue = zlib.crc32(f"{label}{i}".encode()) % 360
        import colorsys
        r, g, b = (int(c * 255) for c in colorsys.hls_to_rgb(hue / 360, 0.88, 0.45))
        im = Image.new("RGB", (w, h), (r, g, b))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([24, 24, w - 24, h - 24], radius=36, outline=(90, 70, 100), width=6)
        try:
            big, small = ImageFont.load_default(size=int(h * .08)), ImageFont.load_default(size=int(h * .032))
        except TypeError:
            big = small = ImageFont.load_default()
        d.text((w * .06, h * .07), f"{label}  ·  placeholder {i + 1}", fill=(60, 45, 70), font=big)
        body = textwrap.fill(prompt, width=int(w / (h * .032 * .55)))
        d.multiline_text((w * .06, h * .22), body, fill=(60, 45, 70), font=small, spacing=int(h * .012))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        out.append(buf.getvalue())
    return out


PROVIDERS = {"openai": gen_openai, "gemini": gen_gemini, "placeholder": gen_placeholder}


# ---------------------------------------------------------------- main

def load_dotenv() -> None:
    env = bk.ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate draft illustrations")
    ap.add_argument("book")
    ap.add_argument("targets", nargs="*", help="char:<id>, cover, p01 …")
    ap.add_argument("--missing", action="store_true", help="every target that has no image yet")
    ap.add_argument("--redraw", action="store_true", help="pages with status needs_redraw")
    ap.add_argument("--variants", type=int, default=1)
    ap.add_argument("--note", default="", help="extra direction appended to each prompt")
    ap.add_argument("--provider")
    ap.add_argument("--model")
    ap.add_argument("--dry-run", action="store_true", help="show targets and required confirmation without generating")
    ap.add_argument("--confirm-batch", metavar="COUNT:PROVIDER:MODEL",
                    help="confirm a paid batch of more than 6 images after user approval")
    ap.add_argument("--replace-dropin", action="store_true",
                    help="allow regeneration of user-supplied artwork on explicitly named targets")
    args = ap.parse_args()
    if args.variants < 1:
        ap.error("--variants must be at least 1")
    load_dotenv()

    try:
        bdir = bk.book_dir(args.book)
        book = bk.load(bdir)
        cfg = dict(book.get("image_gen", {}))
        provider = args.provider or os.environ.get("IMAGE_PROVIDER") or cfg.get("provider", "placeholder")
        if provider not in PROVIDERS:
            raise GenError(f"Unknown provider '{provider}' (openai, gemini, placeholder)")
        model = args.model or os.environ.get("IMAGE_MODEL") or \
            (cfg.get("model") if cfg.get("provider", provider) == provider else None) or DEFAULT_MODELS[provider]

        def canonical_target(name: str) -> str:
            kind, item = bk.resolve_target(book, name)
            if kind == "char":
                return f"char:{item['id']}"
            return bk.page_id(item) if kind == "page" else "cover"

        explicit = {canonical_target(name) for name in args.targets}
        targets = [canonical_target(name) for name in args.targets]
        if args.missing:
            targets += [f"char:{c['id']}" for c in book.get("characters", []) if not c.get("reference_images")]
            if not book.get("cover", {}).get("image"):
                targets.append("cover")
            targets += [bk.page_id(p) for p in bk.pages(book) if not p.get("image")]
        if args.redraw:
            targets += [bk.page_id(p) for p in bk.pages(book) if p.get("status") == "needs_redraw"]
        targets = list(dict.fromkeys(targets))
        targets.sort(key=lambda t: 0 if t.startswith("char:") else 1)  # reference sheets first
        selected = []
        for t in targets:
            kind, item = bk.resolve_target(book, t)
            source = item.get("image_source")
            if kind == "char" and item.get("reference_images"):
                source = item.get("reference_image_sources", {}).get(item["reference_images"][-1])
            if source == "dropin" and not (t in explicit and args.replace_dropin):
                if t in explicit:
                    raise GenError(f"{t} uses user-supplied artwork. Use --replace-dropin only when the user asks to regenerate it.")
                print(f"Skipping {t}: user-supplied artwork")
                continue
            selected.append(t)
        targets = selected
        if not targets:
            print("Nothing to generate. Name targets (char:<id>, cover, p01) or use --missing / --redraw.")
            return

        w, h = bk.viewport(book)
        print(f"Provider {provider} · model {model} · {len(targets)} target(s) · {args.variants} variant(s) each")
        count = len(targets) * args.variants
        if provider != "placeholder" and count > 6:
            confirmation = f"{count}:{provider}:{model}"
            print(f"Paid batch of {count} images requires --confirm-batch {confirmation}")
            if not args.dry_run and args.confirm_batch != confirmation:
                raise GenError("Get the user's approval of this batch before generating. Use --dry-run to review the plan.")
        for index, t in enumerate(targets):
            book = bk.load(bdir)  # reload so a new character sheet is used by the pages after it
            kind, item = bk.resolve_target(book, t)
            prompt = bk.prompt_for(book, kind, item)
            if args.note:
                prompt += " " + args.note
            refs = bk.reference_images(bdir, book, kind, item)
            print(f"\n{t}: {len(refs)} reference image(s)\n  {prompt[:220]}{'…' if len(prompt) > 220 else ''}")
            if args.dry_run:
                continue
            quota_error = None
            try:
                if provider == "placeholder":
                    imgs = gen_placeholder(prompt, refs, args.variants, model, cfg, w, h, label=t)
                else:
                    imgs = PROVIDERS[provider](prompt, refs, args.variants, model, cfg, w, h)
            except QuotaError as error:
                quota_error = error
                imgs = error.images
            tmp = bdir / "incoming" / ".gen"
            tmp.mkdir(parents=True, exist_ok=True)
            for i, data in enumerate(imgs, 1):
                f = tmp / f"{t.replace(':', '-')}-{uuid.uuid4().hex[:6]}.png"
                f.write_bytes(data)
                rel, note = bk.attach_image(bdir, book, kind, item, f, "placeholder" if provider == "placeholder" else "generated")
                print(f"  → {rel}{note}")
            if imgs:
                if kind != "char":
                    item["last_prompt"] = prompt
                bk.save(bdir, book)
            if quota_error:
                print(f"ERROR: {quota_error}", file=sys.stderr)
                try:
                    pack = bk.write_prompt_pack(bdir, book, targets[index:], args.note)
                    print(f"Prompt pack for the unfinished targets: {pack}")
                except (bk.BookError, OSError) as error:
                    print(f"Couldn't write the prompt pack: {error}", file=sys.stderr)
                sys.exit(1)
        if not args.dry_run:
            print("\nDone. Run: python3 scripts/book.py preview", bdir.name)
    except (GenError, bk.BookError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
