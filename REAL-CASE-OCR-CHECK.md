# OCR check on the supplied case PDF

I inspected the document locally. It has 278 pages, including 195 with fewer than 30 extractable characters. The number is the rebuild's trigger for OCR and includes some pages with little text by design. Two pages have a 270° PDF rotation.

The sample contains 13 low-text pages spread through the document, including both rotated pages. It includes printed notices, tables, photocopies, handwriting, stamps, and newspaper columns. The comparison renders pages at 300 DPI and uses the original project's installed language data with English, Hindi, Marathi, and the two English-first combinations. I checked a subset of visible dates, names, headings, references, section numbers, and an amount on three pages. The report records field categories and counts without reproducing values.

Sample pages (one-based): 23, 42, 59, 77, 98, 115, 133, 150, 168, 186, 203, 271, and 272. The field check uses pages 23, 271, and 272.

The PDF does not have an independent transcription. The field check uses literal matching after folding case, whitespace, and Unicode decimal digits. The results describe the selected fields and pages. The test does not measure overall character error rate, check handwriting accuracy, or establish correctness for the full document.

## Field results

- On page 23, English and both bilingual settings matched the heading, date, and a printed name. None matched the selected reference exactly. Hindi and Marathi alone each matched only the date.
- On page 271, English and both bilingual settings matched the newspaper title, publication date, and legal section. None matched the selected printed amount exactly. Hindi and Marathi alone matched none of the four fields.
- On the Marathi newspaper scan on page 272, Hindi, Marathi, and both bilingual settings each matched all four selected fields. English alone matched none.

For a document mixing English and Marathi like this one, start with `eng+mar`. In this spot check `eng+hin` tied it, so the sample does not establish a winner between the combinations. Review amounts and reference numbers directly against the source before using OCR text for legal or financial decisions.

## Searchable PDF verification

The rebuild ran `eng+mar` on the 13-page sample. All 13 output pages contained extractable text and rendered pixel-for-pixel identically to the corresponding sample input pages at 72 DPI, including the two rotated pages. The full 278-page PDF was inspected to select pages. The OCR and page comparison were performed on the sample.
