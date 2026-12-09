# Product

<!-- impeccable:product-schema 1 -->

Inferred from the repository and the original talkingscores.org; not yet confirmed in an interview.

## Platform

web

## Users

Blind and partially sighted musicians who need to learn a piece from sheet music: screen-reader users, braille-display users and screen-magnifier users, often at 200–400% zoom. Second audience: the sighted teachers, parents and accessibility staff who find the site and set it up for them.

## Product Purpose

Turns a MusicXML file into a talking score: every bar written out in words, with playback of any range of bars. Success is a reader opening their own score and learning it bar by bar without sighted help.

## Positioning

Works from the notation itself, so the words describe exactly what the file holds: pitch, rhythm, dynamics, repeats, voices, chord symbols and lyrics. The reader chooses the wording, and can download the result as a web page, plain text or braille.

## Operating Context

Readers arrive with a file exported from MuseScore, Sibelius or Dorico, a link to one, or nothing; the built-in library (Find a score) covers the last case. Readers often work alongside a teacher or ensemble and move bar by bar.

## Capabilities and Constraints

- Opens .musicxml, .xml and .mxl up to 10 MB; PDFs and photos only where the scanning reader is set up.
- Reading styles: Standard, Plain, Compact, Braille and Reference.
- Light, dark and high-contrast themes and three text sizes, set on the reading page and remembered for every page.
- Terminology is fixed by the termbase in CLAUDE.md.

## Brand Commitments

A separate version of Talking Scores by Ben Timms; the credit stays in every page footer.

## Evidence on Hand

Real output from the reading engine on the built-in library (music21 corpus). No testimonials, user numbers or press exist; never invent them.

## Product Principles

1. The reader's assistive technology is the interface: headings, order and labels come first, paint second.
2. Show the real output, never a description of it.
3. One task per page, and every finished step names the next.
4. Candid about limits.

## Accessibility & Inclusion

WCAG 2.2 AA as the floor; reflow at 400% with no sideways scrolling; targets at least 44 px; every theme passes contrast.
