# Flow 06 — Build the EPUB

**Input:** every page `approved`, with no placeholders.
**Output:** `books/<slug>/dist/<slug>.epub`, validated.

1. `python3 scripts/book.py check <slug> --final`: it must report 0 errors. Fix anything it lists
   (unapproved pages, missing alt text, placeholders).
2. `python3 scripts/book.py epub <slug> --compress`
   - `--compress` converts images to JPEG at page size (much smaller files). Leave it off only if the
     user wants lossless PNGs.
   - It runs EPUBCheck automatically. If EPUBCheck isn't installed: `brew install epubcheck`.
3. If EPUBCheck reports errors, fix the cause in the manifest or `scripts/book.py` and rebuild. Never
   hand-edit files inside `build/`.
4. Open the file to look at it: `open books/<slug>/dist/<slug>.epub` (Apple Books on a Mac). Page through
   the cover and at least 3 pages.
5. Report the file path, size, page count and the EPUBCheck result. Mention that the EPUB is
   fixed-layout (each page looks exactly as designed), that the words are real text for read-aloud and
   screen readers, and that every picture has a description.
6. Snapshot the release: `python3 scripts/book.py next-round <slug> -m "release v1"`.

**Where it works:** Apple Books, Kobo, Google Play Books and Thorium handle fixed-layout EPUB 3 well.
Amazon Kindle needs its Kids' Book Creator or a conversion step, so treat that as a separate task.
