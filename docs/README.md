# The round 3 deck

`outliers_aureka_2026_uc2_round3.pdf` is the deck as it should be shown; the
`.pptx` is the same eleven slides as full-bleed images, so it opens and
projects from PowerPoint, with the speaking note on each slide.

`deck.html` is the source. It is one self-contained file: edit the text, then

```bash
node build.mjs deck.html deck.pdf      # the build scripts live beside the repo
```

or simply open it in a browser and print to PDF at 1600 × 900.

Every figure on the slides comes from the running system or from
`python -m backend.evaluate`. If a number here stops matching the code,
the deck is wrong, not the code.
