# What an agent reading only text would miss

Use after the Markdown copies exist. Go through the site as a person meets it (every view, scene, button, hover,
video, picture) and ask for each: does its meaning reach an agent that reads only the HTML text and the Markdown? Write
the answer as a table, as below. For each gap give it words, from the thing's own source where one exists, and link the
new text from the page, its Markdown copy and `llms.txt`. Keep the words you write as content (beside the site's other
content files), so the build carries them to every output and the generator still only reformats.

## Cases and what to write

| On the site | What to write | Where its words come from | Say plainly |
|---|---|---|---|
| A film or video | A transcript: every spoken line in order with its `m:ss` time, plus the on-screen text and what the pictures show | The film's script or its speech transcription with word times; on-screen notes from the edit | How the transcript was made and whether it was made from the final cut. If the film was edited after transcription, say which part wasn't transcribed again |
| A diagram or drawing | "The diagram in words": every part with what it does, every label on it, and every arrow as `From → To: label` | The drawing's own data (parts, labels, connections), not a new description | Anything the drawing shows only by colour or position, and what that means |
| An animated scene | What happens in it, in a few sentences, in the page text and the Markdown at the point where it plays ("On screen: ...") | The scene's script, the film's notes for the same moment | |
| Which part of a picture a step points at (highlights, rings, zoom) | One line at each step where it changes ("On the drawing: ...") | The step's own configuration | |
| Details shown on hover, tap or in a panel | The same words in the Markdown, beside the thing they belong to | The component's data | |
| Pictures | Alt text that says what the picture shows, and the caption once | The picture and its caption | |
| The link-preview image | `og:image:alt` with what the image shows | The image | |
| Audio other than speech (music, sound effects) | A line if it carries meaning | | If you didn't check it, say so |

## What to leave out, and say so

Motion with no meaning of its own: scroll effects, fades, zoom transitions, timing. Colours whose meaning is already in
the words beside them. Decoration. Write one line in the result naming what was left out and why, so the owner can
disagree.

## Example (LysRev, December 2026)

| On the site | Reached an agent before? | After |
|---|---|---|
| Story text, quotes, captions, links | yes, once the text was in the HTML and `index.md` | unchanged |
| The animated scene in chapter 1 | no | described in `index.md` and the page text, from the film's notes |
| Which parts of the drawing each step points at | no | an "On the drawing" line where it changes |
| The drawing, its labels and arrows | partly | `diagram.md`, from the drawing's own data |
| Details on hover or tap | in `index.md` | also in `diagram.md` |
| The film: speech and pictures | no | `film-transcript.md`: 43 spoken lines with times and 40 on-screen notes; the file says the times come from a transcription made before a short clip was spliced in |
| The link-preview image | no | `og:image:alt` on both pages |
| Pictures in chapter 2 | yes (alt text, captions) | unchanged |

Left out: scroll effects, fades and the zoom; the colours of status dots (their meaning is in the words beside them);
any sound besides speech (not checked, and said so).
