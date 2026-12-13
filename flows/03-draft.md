# Flow 03 — Draft: page text, illustration briefs and sample images

**Input:** the approved bible.
**Output:** every page in `book.json` with text, brief and alt text; draft images for the cover and
key pages (or all pages); a preview.

1. **Storyboard first, in the manifest.** Write `pages[]`, numbered from 1 with no gaps:
   ```json
   {"n": 3, "text": "Hazel has a red hat.", "characters": ["hazel"], "text_position": "bottom",
    "status": "draft",
    "illustration_brief": "Hazel in her garden holding up a red hat, surprised; morning; low fence behind.",
    "alt": "Hazel the hedgehog holds up a red hat in her garden."}
   ```
   - Story shape: page 1 sets the scene, the middle builds the problem with a repeating pattern, the last
     2–3 pages turn and resolve.
   - `illustration_brief`: one moment, who is in it, what they're doing, the setting and the mood. Don't
     describe the characters' looks: their `visual_prompt` is added automatically.
   - `text_position`: put it wherever the picture has calm space (sky at the top, ground at the bottom).
     Vary it if that helps the composition.
   - Fill `cover.illustration_brief`, `cover.alt` and `cover.characters`.
2. **Check the words.** Run `python3 scripts/book.py check <slug>` and fix the reading-level warnings
   (or add deliberate words to `phonics.extra_allowed`).
3. **Sample images.** By default, generate the cover plus 2–3 key pages (the first page, the problem and
   the ending) so the user can judge the look cheaply:
   `python3 scripts/gen_image.py <slug> cover p01 p06 p12`
   If they asked for all pages, use `--missing` (and confirm the count first if it's more than 6).
   Skip any page the user said they'll supply and export those targets with
   `book.py prompt-pack <slug> <targets…>`. If image generation becomes unavailable, use the
   illustration handoff in `AGENTS.md`.
4. **Look at what came back.** Open each new image (Read the PNG). Check that it matches the brief, the
   characters look like their reference sheets, there's no stray text, and the text area is calm. Mark
   obvious misses as `needs_redraw` and regenerate them once before showing the user.
5. **Preview and report.** `python3 scripts/book.py preview <slug> --open`. In chat, list the story text
   page by page (it's short) and say which pages have images. Ask for feedback on three things: the
   story, the text level and the look. Set `workflow.story_approved` to `false` while the story
   is in review. Use flow 04 to handle feedback and record explicit approvals.
