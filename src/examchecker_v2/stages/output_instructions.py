from __future__ import annotations

COMMON_OUTPUT_INSTRUCTIONS = r"""Return exactly one JSON object that conforms to the supplied schema. Do not include text outside the JSON object. In a JSON string, encode each literal backslash as two backslashes in the JSON source so JSON decoding preserves one backslash. For example, the JSON source {"frac":"\\frac{a}{b}","square":"\\blacksquare","theta":"\\theta","neq":"\\neq","right":"\\right)"} represents strings containing \frac{a}{b}, \blacksquare, \theta, \neq, and \right).

Never write a TeX command with only one JSON-source backslash: for example, the JSON source "\frac" is parsed as FORM FEED plus "rac", and "\blacksquare" is parsed as BACKSPACE plus "lacksquare". Encode the TeX backslash as "\\", including for commands beginning with b, f, t, n, or r. JSON escapes such as \n and \t may still be used for intentional line breaks or tabs. Do not emit other non-content control characters such as NUL, ESC, or DEL."""

STAGE_OUTPUT_INSTRUCTIONS = {
    "stage2": r"""Write your independent solution in answer_text. Preserve the mathematical content and notation you intend to express when encoding the JSON string; do not let JSON escaping change a formula or a LaTeX command. This is an output-encoding rule only: solve the problem as instructed and do not add, remove, or repair mathematical steps for formatting purposes.""",
    "stage3": r"""If a finding contains mathematical notation, preserve that notation when encoding the JSON string. Do not replace, omit, or reinterpret a formula to satisfy JSON syntax.""",
    "stage4": r"""If a finding contains mathematical notation, preserve that notation when encoding the JSON string. Do not replace, omit, or reinterpret a formula to satisfy JSON syntax.""",
    "stage5a": r"""Preserve the mathematical reasoning and notation you intend to report when encoding mathematical_reason as a JSON string. JSON escaping must not change a formula or LaTeX command. Do not change the judgment or mathematical conclusion to address a formatting issue.""",
    "stage5b": r"""Preserve the mathematical reasoning and notation you intend to report when encoding mathematical_reason as a JSON string. JSON escaping must not change a formula or LaTeX command. Do not change the judgment or mathematical conclusion to address a formatting issue.""",
    "5q": r"""Preserve the mathematical reasoning and notation you intend to report when encoding mathematical_reason as a JSON string. JSON escaping must not change a formula or LaTeX command. Do not change the judgment or mathematical conclusion to address a formatting issue.""",
    "5qa": r"""Preserve the mathematical reasoning and notation you intend to report when encoding mathematical_reason as a JSON string. JSON escaping must not change a formula or LaTeX command. Do not change the judgment or mathematical conclusion to address a formatting issue.""",
    "5qb": r"""Preserve the mathematical reasoning and notation you intend to report when encoding mathematical_reason as a JSON string. JSON escaping must not change a formula or LaTeX command. Do not change the judgment or mathematical conclusion to address a formatting issue.""",
    "5a": r"""Preserve the mathematical reasoning and notation you intend to report when encoding mathematical_reason as a JSON string. JSON escaping must not change a formula or LaTeX command. Do not change the judgment or mathematical conclusion to address a formatting issue.""",
    "5b": r"""Preserve the mathematical reasoning and notation you intend to report when encoding mathematical_reason as a JSON string. JSON escaping must not change a formula or LaTeX command. Do not change the judgment or mathematical conclusion to address a formatting issue.""",
}


def build_system_prompt(stage: str, system: str) -> str:
    parts = [system, COMMON_OUTPUT_INSTRUCTIONS]
    stage_instructions = STAGE_OUTPUT_INSTRUCTIONS.get(stage)
    if stage_instructions is not None:
        parts.append(stage_instructions)
    return "\n\n".join(parts)
