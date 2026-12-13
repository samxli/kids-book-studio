# Flow 04 — Revise from feedback

**Input:** the user's feedback, in any form: "make Hazel's scarf blue", "page 5 needs a joke",
"I dropped in new images for 2 and 7", "go back to the version from round 2".
**Output:** an updated book, a new round preview, and a short changelog.

For an approval-only reply, record the decision and continue from the applicable checkpoint.
Start a revision round when the request changes the book.

1. **Start a round.** `python3 scripts/book.py next-round <slug> -m "<one-line summary of the feedback>"`.
   This snapshots the manifest so the change can be undone.
2. **Sort each piece of feedback by level.** Then make the change at that level and work out what it
   affects:

   | Level | Examples | Change | Then |
   |---|---|---|---|
   | Bible: character | new color, outfit, species | `bible/characters/<id>.md`, `locked_traits`, `visual_prompt` | regenerate `char:<id>`; mark every page that lists the character `needs_redraw` |
   | Bible: style | "more watercolor", palette | `style-guide.md`, `style.image_prompt_prefix` | mark all generated pages `needs_redraw`, but leave drop-ins alone |
   | Story | plot, new page, reorder | `pages[]` (renumber 1..N), text, briefs | `needs_redraw` where the brief changed |
   | Text only | wording, level | `text` | no new image needed |
   | One picture | "page 4: make it night" | that page's `illustration_brief` | regenerate that page; or for a small tweak, use `--note "..."` |
   | Drop-ins | "I added images" | `python3 scripts/book.py ingest <slug>` | report anything it skipped or warned about |
   | Pick a variant | "use the 2nd one for p03" | `python3 scripts/book.py pick <slug> p03 2` | — |
   | Undo | "go back to round 2" | `python3 scripts/book.py restore <slug> r02` | — |

   Never regenerate a page whose `image_source` is `dropin` unless the user names that page. If a style
   change makes a drop-in look out of place, tell them instead.
3. **Regenerate.** `python3 scripts/gen_image.py <slug> --redraw` (characters first if any changed).
   Confirm the count first if it's more than 6 images. Look at the results as in flow 03, step 4.
4. **Check.** `python3 scripts/book.py check <slug>`.
5. **Changelog.** Write `review/round-NN/notes.md`: the feedback, what changed, which pages, and
   anything you chose not to do and why.
6. **Preview and report.** `python3 scripts/book.py preview <slug> --open`. In chat: 2–4 lines on what
   changed. Then ask if anything else needs changing, or whether they're ready to approve pages.
   When the user approves pages ("1–6 are good"), set those pages to `approved`. Record explicit
   brief, bible, and story approvals in `workflow`. Reopen review for approvals affected by the changes.
