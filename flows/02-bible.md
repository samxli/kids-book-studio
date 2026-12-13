# Flow 02 — Story bible: characters, style and reference images

**Input:** `brief.md`.
**Output:** `bible/style-guide.md`, `bible/characters/<id>.md`, `characters[]` and `style` in `book.json`,
one reference-sheet image per character, and a preview.

1. **Style guide.** Fill `bible/style-guide.md` from the brief: art style, line, a 5–7 color palette with
   hex values, background rules, and the "do not" list. Write `style.image_prompt_prefix`: one sentence
   that starts every image prompt (medium, texture, palette, light, level of detail). Copy `art_style`
   and `palette` into `book.json → style`.
2. **One sheet per character.** Copy `templates/character-sheet.md` to `bible/characters/<id>.md`
   (id is lowercase, no spaces). Give every character **2–3 locked visual traits** that are easy to spot
   at thumbnail size: a colored scarf, one floppy ear, a striped tail. Write a `visual_prompt` that names
   the species or type, body shape, main colors and the locked traits, with no personality.
3. **Add to `book.json → characters`:**
   ```json
   {"id": "hazel", "name": "Hazel", "species": "hedgehog", "sheet": "bible/characters/hazel.md",
    "locked_traits": ["red scarf", "..."], "visual_prompt": "..."}
   ```
4. **Reference images.** Ask whether they want 1 or several variants per character (`--variants 3` lets
   them pick a favourite). Then run:
   `python3 scripts/gen_image.py <slug> char:<id> [char:<id2>] --variants N`
   If they'll make the sheets themselves or image generation is unavailable, follow the illustration
   handoff in `AGENTS.md` and export the unfinished `char:<id>` targets.
   The **last** entry in `reference_images` is the one sent with pages, so if they prefer an earlier
   variant, move it to the end of the list.
5. **Preview and report.** Run `python3 scripts/book.py preview <slug> --open`. Tell them which variant
   is current for each character, and ask them to approve the look before you draft pages. Locking
   characters now saves a lot of redrawing later. Set `workflow.bible_approved` to `false`
   while it is in review and to `true` when they approve the look.
