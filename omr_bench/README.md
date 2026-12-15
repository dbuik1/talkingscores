# Score-reader test bench

Compares programs that read sheet music from an image (optical music
recognition) on the same pages, and scores each against a known answer. It
decides which reader the site uses for uploaded PDFs and photos, including
readers trained here.

The bench is separate from the site: it has its own Python environment
(`requirements.txt`), because the scoring tool needs a newer music21 than the
site uses. Nothing in it is imported by the site or its tests.

## Readers compared

| Reader | What it is | How it is given a page |
| --- | --- | --- |
| Audiveris | Open-source, Java, rule-based with trained symbol classifiers | The PDF of clean pages, the image of photos |
| homr | Open-source, Python, segmentation plus a transformer per staff | The image |
| Transcoda | Research model (2026), 59M parameters, whole page to `**kern` | The image |
| Flat | Paid web service, 1 credit a page | The image; needs `FLAT_TOKEN` |

Each is described in `engines.toml` (copied from `engines.example.toml`).
Adding a reader is a new section there: the command to run, and where its
answer ends up.

## Test sets

- **Built from music21** (`sets/ours`): 20 pages from the corpus bundled with music21,
  the opening bars of each score drawn by Verovio onto one A4 page. Six piano
  pieces, three songs, a chorale, three string quartets, three small
  ensembles and four single-line tunes. Built by `bench build`. Phone photos
  of the same pages go in `sets/ours/photos/<page id>.jpg` and are scored
  against the same answers: print `sets/ours/print/all-pages.pdf`,
  photograph each page, and name each photo after its page.
- **Sheet Music Benchmark** (`sets/smb`): 685 real scanned pages with
  answers, from the Universidad de Alicante. Gated and licensed CC BY-NC 4.0:
  request access at https://huggingface.co/datasets/PRAIG/SMB and sign in
  with `hf auth login` before `bench fetch-smb`.

Generated sets and reader output stay out of git (`.gitignore`).

## Scores

For every page, `bench score` records:

- **Error, all**: OMR-NED from [musicdiff](https://pypi.org/project/musicdiff/),
  the measure the Sheet Music Benchmark uses. Edits needed to turn the
  reader's score into the answer, divided by the symbols in both. 0 is
  perfect, 1 is nothing right; a page the reader failed on counts as 1.
- **Error, notes**: the same, counting only notes and rests.
- **Dynamics, articulations, lyrics**: how many of the answer's markings the
  reader found in the same bar. These are what a talking score reads out
  besides the notes.
- **Seconds a page**.

Results go to `runs/<set>/scores.csv` (one row per reader and page) and
`runs/<set>/summary.md` (tables by kind of page and by texture).

## Training a reader

`spark_train.sh` trains homr's transcription model on the Spark and adds the
result to the bench as the reader `homr-spark`, scored against stock homr on
the same pages.

homr publishes only its finished ONNX models, so training starts from scratch
on the open scores homr itself uses: OpenScore Lieder and String Quartets,
GrandStaff, Camera-PrIMuS, PDMX and MuseTrainer. It first downloads the scores
and draws the training pages with MuseScore, then trains at low priority under
a 48 GB memory cap (`TRAIN_MEMORY` changes it) until stopped. `status` shows
the latest scores.

```
bash omr_bench/spark_train.sh          # set up and start training in the background
bash omr_bench/spark_train.sh status   # progress, latest scores, GPU use
bash omr_bench/spark_train.sh stop     # stop; starting again resumes from the last epoch
bash omr_bench/spark_train.sh export   # add the finished model to the bench
bash omr_bench/spark_bench.sh run      # score it against the other readers
```

Camera-PrIMuS is licensed CC BY-NC 4.0, so the trained model is for
non-commercial use.

`spark_transcoda.sh` keeps training Transcoda's released model on freshly
drawn pages and adds the result to the bench as the reader `transcoda-spark`.
Transcoda's own training started from an image encoder that was never
published, so this starts from the released weights instead
(`transcoda-init-from.patch` adds `--init_from` to its `train.py`). Pages are
drawn from OpenScore Lieder and String Quartets and from GrandStaff:
60,000 to train on (`TRAIN_PAGES` changes it) and 500 to check progress.
It runs at low priority under the same memory cap.

```
bash omr_bench/spark_transcoda.sh          # set up, then draw pages and train in the background
bash omr_bench/spark_transcoda.sh status   # progress and GPU use
bash omr_bench/spark_transcoda.sh stop     # stop; starting again resumes from the last checkpoint
bash omr_bench/spark_transcoda.sh export   # add the best checkpoint to the bench
```

## When a trained reader replaces the site's reader

A reader from `spark_train.sh` or `spark_transcoda.sh` replaces the one the
site runs when one `bench score` over the photos in `sets/ours/photos` and the
Sheet Music Benchmark shows all of these:

- Its **Error, notes** is lower than the current reader's on both sets.
- Its **Error, all** is no higher than the current reader's on both sets.
- It fails on no more pages than the current reader.
- It finds at least as many dynamics, articulations and lyrics, since a
  talking score reads them out.
- Its slowest page finishes within `DJANGO_SCORE_READER_TIMEOUT` (600 seconds
  unless set) on the machine that serves the site.

Until a reader passes all five, training continues and the site keeps its
current reader.

## Running it

On the DGX Spark, `spark_bench.sh` installs everything in `~/omr` and reads
one page with each reader to prove it works; `spark_bench.sh run` then reads
every page and writes the scores.

By hand, in the bench environment:

```
python -m omr_bench.bench build
python -m omr_bench.bench run --engine homr audiveris
python -m omr_bench.bench score
```

`run` skips pages a reader has already read; `--force` reads them again.

Checks for the bench itself:

```
python -m unittest discover -s omr_bench/checks -p "*_test.py" -t .
```
