# Publication candidates and author decisions

This repository is a private staging copy at
<https://github.com/shintaromori/examchecker-v2-public>. The Japanese paper
PDF is included as described below. Other excluded items remain pending
author/content decisions; this repository must remain private.

## Paper files

| Candidate | Intended role | Current treatment |
|---|---|---|
| `main_en.pdf`, 39 pages; SHA-256 `7f456b61c0c9fcd33c1f3f5717c834fa0a87f720b09cfa8f82cb6de8be7ec457` | Journal submission / possible preprint | Not included. Add after arXiv publication and list the assigned arXiv URL. |
| `main_ja.pdf`, 36 pages; SHA-256 `43891cec5b173948b3c89b206f357ab093f55aefaed4885ef1ddd0bd89f963d1` | Detailed research and technical supplement | Included at `papers/paper1/main_ja.pdf`. Authors confirmed the paper's exam-question quotations for inclusion. No LaTeX sources are included. |

The paper title is “Development and Empirical Evaluation of an LLM-Based
Review Support System for University Mathematics Entrance Examinations.”
Only the Japanese PDF is included. Neither paper's LaTeX source is distributed.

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

## Rights status, citation, and identifiers

Author decisions still required:

- No MIT or other permissive license is adopted. All rights in the software,
  paper, and experiment data remain with their respective copyright holders;
  no license for modification, redistribution, or commercial use is granted.
- Review the provided author names and ORCIDs in `CITATION.cff`.
- Keep this repository private; any separate public-release decision requires
  further author instruction.
- Add the DOI only after assignment. Add an arXiv identifier only after an
  approved submission and identifier assignment.
- Confirm the final journal/preprint status and the version of the paper to
  cite.

`LICENSE` and `CITATION.cff` state the all-rights-reserved, view-and-verify
position. `CITATION.cff` includes the provided authors and repository URL; DOI
and arXiv identifiers remain omitted until assigned. The GitHub repository
remains private; no public release, arXiv submission, or journal submission
has been performed.
