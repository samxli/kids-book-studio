# Flow 01 — Brief: start a book

**Input:** the user's description of characters and plot (in chat, or a file they point to).
**Output:** `books/<slug>/` with a filled `brief.md` and the basics in `book.json`.

1. **Pick a slug** from the working title (lowercase, hyphens), e.g. `hazel-shares-her-garden`.
   Run `python3 scripts/book.py new <slug> --title "<Title>"`.
2. **Fill `brief.md`** from what the user said. Copy their wording where you can. For each blank,
   propose something and mark it `(proposed)` so they can see what was their idea and what was yours.
3. **Ask only what you can't sensibly propose**, at most 3 questions in one message. Usually:
   - reading level: does the child read it (early-reader) or an adult (read-aloud)?
   - page count, if not given (12 is a good default; 4–6 for a quick test)
   - images: generated drafts, their own drop-ins, or a mix
   If they're not around, use the defaults (early-reader, 12 pages, generated drafts) and say so.
4. **Set the basics in `book.json`:** `title`, `author`, `reading_level`, `target_pages`, `language`,
   `description` (one sentence), `phonics.focus` and `phonics.sight_words` from the brief, and
   `image_gen.provider` / `model` if they named a tool.
5. **Show the brief back** in 5–8 lines: premise, characters, reading level, length and look. Ask:
   Set `workflow.brief_approved` to `false` while it is in review. Ask whether they are ready
   for character design. Record `true` when they approve the brief, then go to flow 02.
