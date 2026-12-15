# Publication candidates and author decisions

This repository is public at
<https://github.com/shintaromori/examchecker-v2-public>. Its remote `main`
remains the v2.0.3 Paper 1 baseline. The v2.1.0 release candidate is prepared
on a separate local branch; it has not been pushed or published as a GitHub
Release. Final push and Release publication require the research lead's
instruction.

## v2.1.0 release candidate

The candidate contains v2.1.0 source, configuration, tests, usage/database
documentation, release notes, and one sanitized aggregate Stage 5 metrics CSV.
It does not contain the v2.1.0 internal performance report, per-run decisions,
problem/case identifiers, rationales, prompts, SQLite databases, or raw
provider responses. The Mutation design-label limitation and the absence of
correctness Gold for generated answer B are stated in the public results.

The candidate does not include v2.2.0 material, Curriculum Gold/D8 assets,
Paper 2 C-P network results, or adversarial Mutation-generation code.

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
5. **v2.1.0 performance export:** only aggregate counts/rates are included.
   The v2.1.0 Mutation subquestion-3 labels are treated as design expectations
   rather than expert-confirmed labels. Stage 5B accuracy is unassessed.
6. **Official source PDFs:** only official Hirosaki University URLs and
   identification metadata are included. No university PDF is redistributed.

## Rights status, citation, and identifiers

Author decisions still required:

- No MIT or other permissive license is adopted. All rights in the software,
  paper, and experiment data remain with their respective copyright holders;
  no license for modification, redistribution, or commercial use is granted.
- Review the provided author names and ORCIDs in `CITATION.cff`.
- The v2.1.0 public-release direction is approved. Do not push this candidate
  or create a GitHub Release until the research lead gives the final
  instruction.
- Do not change the existing v2.0.3 tag/history or the all-rights-reserved
  license. Keep v2.2.0 and later out of this release.
- Add the DOI only after assignment. Add an arXiv identifier only after an
  approved submission and identifier assignment.
- Confirm the final journal/preprint status and the version of the paper to
  cite.

`LICENSE` and `CITATION.cff` state the all-rights-reserved, view-and-verify
position. `CITATION.cff` includes the provided authors and repository URL; DOI and arXiv
identifiers remain omitted until assigned. The repository is already public,
but this v2.1.0 candidate branch has not been pushed and no GitHub Release,
arXiv submission, or new journal submission has been performed.
