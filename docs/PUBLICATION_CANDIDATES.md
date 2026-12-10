# Publication candidates and author decisions

This repository is a private staging copy at
<https://github.com/shintaromori/examchecker-v2-public>. The following items
are not cleared for public release and are intentionally not bundled. Complete
the author decisions before changing visibility or making a public release.

## Paper files

| Candidate | Intended role | Current treatment |
|---|---|---|
| `main_en.pdf`, 39 pages; SHA-256 `7f456b61c0c9fcd33c1f3f5717c834fa0a87f720b09cfa8f82cb6de8be7ec457` | Journal submission / possible preprint | Not included. Confirm the submission/preprint policy and whether any exam statement, translation, or figure requires rights clearance. |
| `main_ja.pdf`, 36 pages; SHA-256 `bd6f1fbf69b46318e28b65cc5203a54916d54517b2076376257d08cd163eda33` | Detailed research and technical supplement | Intended for inclusion, but not included yet. Review Appendix C onward and all examples, figures, and appendices for reproduced or translated exam content. |

The paper title is “Development and Empirical Evaluation of an LLM-Based
Review Support System for University Mathematics Entrance Examinations.”
Neither PDF/TeX nor their figures are copied into this repository.

## Dataset and experiment materials

1. **Gold answer A files:** intended for release as research-created solutions.
   Confirm that the selected answer files do not reproduce the protected
   statement beyond the permitted scope and approve the exact files or a
   separately redacted export. Preserve the provenance: ChatGPT-generated;
   mathematical correctness checked by Mori and Nogata; not an official
   university answer.
2. **Mutation input overlays:** the Q/A labels are expert-confirmed and the
   categorical judgments are included. The original and changed text, TeX
   diffs, and full case definitions remain excluded until rights clearance.
3. **Raw experiment records:** the SQLite databases and LLM requests/responses
   include question and answer content. Decide whether a further
   rights-reviewed redaction can be released; no raw database is included now.
4. **Analysis outputs:** only numeric/categorical exports without free-text
   findings are included. Any additional CSV, JSON, Markdown, or log must be
   screened for statements, translations, formulas copied from questions,
   prompts, and API credentials.
5. **Official source PDFs:** only official Hirosaki University URLs and
   identification metadata are included. No university PDF is redistributed.

## Citation, license, and identifiers

Author decisions still required:

- Choose a software license. Decide separately whether and how the
  result/data exports may be reused; code, data, and paper rights need not
  share one license.
- Confirm author order, English spellings, and any ORCID details for a
  `CITATION.cff`.
- Confirm whether this private staging repository should be the public release
  repository and whether a versioned release/tag should be created.
- Add the DOI only after assignment. Add an arXiv identifier only after an
  approved submission and identifier assignment.
- Confirm the final journal/preprint status and the version of the paper to
  cite.

No `LICENSE` or `CITATION.cff` is created while these facts are unresolved.
The private GitHub staging repository exists; no public release, arXiv
submission, or journal submission has been performed.
