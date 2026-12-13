# Kids Book Studio

A workspace for making illustrated kindergarten picture books with a coding-agent CLI (Claude Code, or
any CLI that reads `AGENTS.md`). You describe the characters and story; the agent drafts character
sheets, story text and illustrations; you review and tweak in rounds; then it builds a validated
fixed-layout EPUB 3.

```
brief ─▶ story bible ─▶ draft ─▶ your review ─▶ final production ─▶ EPUB
              ▲            ▲           │
              └────────────┴─ revise ◀─┘
```

## Setup (macOS, once)

```bash
cd kids-book-studio
cp .env.example .env            # add an API key if using a paid image provider
```

The core scripts use Python 3.9 or newer. To install Pillow for placeholder illustrations
and EPUB image compression, set up a virtual environment in the project folder.

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

Install EPUBCheck with `brew install epubcheck` if you plan to validate an EPUB.
Andika is bundled in `assets/fonts/`. If the font files are missing, run `bash scripts/get_fonts.sh`.

## Use it

Open this folder in your coding agent and describe the book you want to make.

> I want to make a picture book about a shy hedgehog named Hazel who learns to share her garden with a noisy crow. It's for a five-year-old.

As you work, ask for what you want in your own words.

| You can say | What the studio does |
|---|---|
| “Show me what Hazel and the crow could look like.” | Prepares the style guide and character references |
| “Draft the story and show me a few sample pages.” | Writes the pages and prepares sample illustrations |
| “Make page 5 funnier.” | Applies your feedback and opens a new review round |
| “Finish the illustrations.” | Fills in the remaining artwork and asks you to review it |
| “I'm out of image credits. Give me the remaining prompts for Google Flow.” | Packages the unfinished illustrations for your image tool |
| “Make the EPUB.” | Builds and checks the EPUB after you approve the pages |
| “Where were we?” or “Let's continue Hazel's book.” | Reads saved approvals and progress to pick up where you left off |

If your agent doesn't load the project instructions automatically, say “Read AGENTS.md and help me make a book.”
Claude Code users can also use the optional shortcuts `/new-book`, `/bible`, `/draft`, `/revise`,
`/produce`, and `/build-epub`.

To see progress from a terminal, run `python3 scripts/book.py context hazel-shares-her-garden`.

Each round writes a review page to `books/<slug>/review/round-NN/index.html` and opens it in your
browser. It shows the characters, cover and every page with the text laid over the picture, plus
reading-level flags and the other candidate images.

## Images

Draft illustrations are PNGs from an image model, set per book in `book.json → image_gen`:

| Provider | Key | Default model |
|---|---|---|
| `openai` | `OPENAI_API_KEY` | `gpt-image-2` |
| `gemini` | `GEMINI_API_KEY` | `gemini-3-pro-image` (Nano Banana Pro) |
| `placeholder` | none | offline cards showing the prompt, for testing the flow for free |

Model names change often. Set `image_gen.model` (or `IMAGE_MODEL` in `.env`) to whatever is current.

For a paid batch above six images, variants included, plan it with `--dry-run`. After the user
approves the batch, rerun it with the displayed `--confirm-batch` argument.

**Character consistency:** each character gets a reference sheet first (`char:<id>`). The latest sheet
is sent with every page that character appears on.

**Your own images:** drop PNG, JPEG or WebP files into `books/<slug>/incoming/`, named after their target:

| File name | Becomes |
|---|---|
| `p03.png`, `page-3.jpg`, `p03-v2.png` | page 3 |
| `cover.png` | the cover |
| `hazel.png`, `char-hazel.png` | a reference sheet for character `hazel` |

Then say "I dropped in images" or run `python3 scripts/book.py ingest <slug>`. Drop-ins are marked as yours, and the
agent won't regenerate them unless you ask. `python3 scripts/book.py prompts <slug>` writes `prompts.md` with
copy-paste prompts for any outside image tool. Images should be 4:3 landscape (1600×1200 by default);
other shapes are cropped to fill the page.

### Use another image tool when credits run out

Say “Give me a prompt pack for the remaining illustrations” or name the cover, characters, and
pages you want to make in Gemini, Google Flow, or another image tool. When the studio's image
script hits a quota or persistent rate limit, it saves a pack for the rest of that batch.

You can also export from the terminal.

```bash
python3 scripts/book.py prompt-pack hazel-shares-her-garden
python3 scripts/book.py prompt-pack hazel-shares-her-garden cover p03 p05
```

Open the ZIP in the current review round. Its `prompts.md` pairs each prompt with the reference
images to attach and the filename to use for the finished art. Generate any new character sheets
first. Put the finished images in the book's `incoming/` folder and say “I added the illustrations”
to import them and open the preview.

Nothing is overwritten: older images stay as candidates (`book.py pick <slug> p03 2`), and each
revision round snapshots the manifest (`book.py restore <slug> r02`).

## Layout

```
CLAUDE.md / AGENTS.md      agent instructions
flows/01…06-*.md           the step-by-step flows the agent follows
.claude/commands/          slash commands (Claude Code)
scripts/book.py            manifest tools: check, preview, ingest, pick, rounds, EPUB build
scripts/gen_image.py       draft image generation (openai | gemini | placeholder)
templates/                 brief, style guide, character sheet, book.json
assets/fonts/              bundled Andika fonts
books/<slug>/              one folder per book (see AGENTS.md)
books/hazel-shares-her-garden/  a 10-page illustrated sample
```

## Try the sample without an API key

```bash
python3 scripts/book.py context hazel-shares-her-garden
python3 scripts/book.py preview hazel-shares-her-garden --open
```

## The EPUB

The EPUB is fixed-layout (`rendition:layout pre-paginated`), with one illustrated page per screen and a
cover. Story text is real, selectable text laid over the picture in a large, clear font. That makes it
work with read-aloud, screen readers and dyslexia settings, and every picture has alt text. It includes
accessibility metadata and passes EPUBCheck. It works in Apple Books, Kobo, Google Play Books and Thorium.
Kindle needs a separate conversion.
