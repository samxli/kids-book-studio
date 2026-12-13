# Flow 05 — Final production

**Input:** a story the user is happy with. Record `workflow.story_approved: true` when the user approves the story.
**Output:** every page drawn, checked and approved by the user.

1. **Fill the gaps.** `python3 scripts/book.py status <slug>` shows pages with no image or a placeholder.
   Ask the user whether they'll drop in any of them. Generate the rest (confirm the count and the
   provider first): `python3 scripts/gen_image.py <slug> <targets…>`.
   For the final art, set `image_gen.quality` to `high` in `book.json` if they want better images.
2. **Consistency pass.** Open every page image in order and compare each against the character reference
   sheets and the style guide. Look for:
   - a locked trait missing or the wrong color (the most common problem)
   - stray letters or signs in the picture
   - a busy area where the text goes
   - a different art style from the other pages, or a crop that cuts off a character
   Fix by regenerating with `--note` naming the problem ("Hazel's scarf must be red"). After 2 failed
   tries on a page, stop and export a prompt pack for that page. If image generation becomes
   unavailable, follow the illustration handoff in `AGENTS.md`.
3. **Text pass.** Read the whole book aloud in order (in your head): flow, repetition, page turns, and
   alt text that describes the actual final image. Run `python3 scripts/book.py check <slug>`.
4. **Metadata.** Confirm `title`, `subtitle`, `author`, `illustrator`, `description`, `language`, and
   `cover.title_overlay` (set it to false if the cover art already has the title painted in by the user).
5. **Fonts.** If `assets/fonts/` is empty, run `scripts/get_fonts.sh` (downloads Andika, which is free
   to use under the SIL Open Font License) so the font is embedded.
6. **Final preview and approval.** `python3 scripts/book.py preview <slug> --open`. Ask the user to
   approve. Set `status: "approved"` only on the pages they approve, then go to flow 06.
