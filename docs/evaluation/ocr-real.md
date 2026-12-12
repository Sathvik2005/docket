# Real OCR evaluation (Tesseract)

The fixture datasets never run a real OCR engine. This run does: synthetic claim forms are rendered as two-page images, degraded, read by Tesseract and run through the label extractor. Reproduce it with `python -m docket.evaluation ocr` (needs Tesseract installed; add `--json FILE` for the raw report). The committed result is [ocr-real.json](ocr-real.json).

**Engine:** tesseract v5.5.3. **Size:** 5 degradation kinds × 6 forms × 8 fields = 240 field reads. Seeded, so repeatable.

| Degradation | Exact field match | Wrong value produced |
|---|---|---|
| clean | 48/48 | 0 |
| blur (Gaussian, radius 1.6) | 48/48 | 0 |
| skew (±2.5°) | 48/48 | 0 |
| low resolution (1/3, upscaled back) | 38/48 | 1 |
| heavy salt-and-pepper noise (4% of pixels) | 1/48 | 15 |

Overall exact match: 183/240 (76%).

## What it says

- Tesseract plus the extractor handle clean, blurred and skewed pages without error. That is the best case: the template is the one the extractor was written for.
- Heavy speckle noise breaks reading almost completely, and 15 of the 48 reads produced a *wrong value* rather than nothing. A wrong value is the dangerous outcome. This suite counts it but does not test whether the validation and review layers catch each one; that check is the next step, and the existing `fields_hard` suite shows two cases where a wrong value passes unflagged.
- Low resolution costs about a fifth of the fields.

## What it does not say

- All forms are synthetic and share one template. This is **not** an accuracy figure for real customer documents. Measuring that needs a labelled set of real (or realistic, de-identified) scans, which this repository does not contain.
- The degradations are ones we picked. The noise level is harsher than most real scans.
- The first run of this evaluation found a real bug: Tesseract output was decoded with the Windows default codepage, so garbage characters from a noisy page crashed the reader. It now decodes as UTF-8 with replacement.
