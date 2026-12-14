"""Pre-built editorial formats for prebunking (Concept Note section 3)."""

TEMPLATES = [
    {
        "id": "myth_busting_explainer",
        "name": "Myth-busting explainer",
        "description": "Lead with the fact, state the myth once with a clear warning label, explain the fallacy, close by repeating the fact.",
        "structure": [
            "Headline stating the FACT (never the myth)",
            "Core fact in the first paragraph",
            "The circulating claim, clearly labelled as false/misleading",
            "Why it is wrong: evidence and sources",
            "Restate the fact and what readers should watch for",
        ],
    },
    {
        "id": "technique_exposure",
        "name": "Technique-exposure article",
        "description": "Inoculate by exposing the manipulation technique itself (fake experts, emotional framing, false dilemma) rather than arguing the specific claim.",
        "structure": [
            "Name the manipulation technique in plain language",
            "Show 2-3 neutral or historical examples of the technique",
            "Show how the current narrative uses it",
            "Give readers a simple heuristic to spot it next time",
        ],
    },
    {
        "id": "trusted_messenger",
        "name": "Trusted-messenger frame",
        "description": "Deliver the prebunk through voices the local audience already trusts (doctors, teachers, community figures), in local language and idiom.",
        "structure": [
            "Identify the trusted messenger for this audience",
            "Messenger states the fact in their own words",
            "Short Q&A addressing the anticipated false claim",
            "Where to verify: local, accessible sources",
        ],
    },
]
