"""Conservative extractive tailoring: move/select facts, never invent claims."""
import re

HEADINGS = re.compile(r"^(?:professional summary|summary|technical skills|skills|experience|work experience|professional experience|selected projects|projects|education(?: and recognition)?|certifications|achievements|recognition)$", re.I)
BULLET = re.compile(r"^[-*•]\s+")

def select_resume(text, jd, tokens, bullet_limit=2, focus="balanced"):
    focus_terms = {
        "backend": "API SQL PostgreSQL backend testing distributed systems",
        "ai_rag": "retrieval embeddings vector evaluation Python RAG indexing",
        "new_grad": "algorithms collaboration testing programming code review",
        "balanced": "API backend retrieval algorithms testing",
    }

    wanted = set(tokens(jd))
    preferred = set(tokens(focus_terms[focus]))
    def relevance(value):
        terms = set(tokens(value))
        return 3 * len(terms & wanted) + len(terms & preferred)
    lines = text.strip().splitlines()
    output, omitted, group = [], [], []
    def flush():
        if not group: return
        # Keep source wording, chronology, employer/project headers and first two
        # strongest bullets for each entry. Only bullet order changes within entry.
        ranked = sorted(enumerate(group), key=lambda pair: (-relevance(pair[1]), pair[0]))
        chosen = ranked[:bullet_limit]
        output.extend(line for _, line in chosen)
        omitted.extend(line for i, line in enumerate(group) if i not in {n for n, _ in chosen})
        group.clear()
    for line in lines:
        stripped = line.strip()
        if BULLET.match(stripped):
            group.append(stripped)
        elif group and stripped and (line[:1].isspace() or stripped[:1].islower()) and not HEADINGS.fullmatch(stripped) and not re.search(r"[|·]|20\d{2}|https?://", stripped):
            # PDF-extracted wrapped bullet continuation.
            group[-1] += " " + stripped
        else:
            flush()
            output.append(stripped)
    flush()
    # Select complete project blocks, keeping each title with its own bullets.
    project_start = next((i for i, line in enumerate(output) if line.lower() in {"projects", "selected projects"}), None)
    if project_start is not None:
        end = next((i for i in range(project_start + 1, len(output)) if HEADINGS.fullmatch(output[i])), len(output))
        blocks = []
        for line in output[project_start + 1:end]:
            if line and not BULLET.match(line) and "|" in line:
                blocks.append([line])
            elif blocks:
                blocks[-1].append(line)
        # Only prune unambiguous block structures. Unknown formats stay intact.
        prefix = output[project_start + 1:end]
        if len(blocks) > 2 and [line for block in blocks for line in block] == prefix:
            ranked = sorted(enumerate(blocks), key=lambda pair: (-relevance(" ".join(pair[1])), pair[0]))
            chosen = {i for i, _ in ranked[:2]}
            omitted.extend("\n".join(block) for i, block in enumerate(blocks) if i not in chosen)
            output[project_start + 1:end] = [line for i, block in enumerate(blocks) if i in chosen for line in block]
    # Reorder existing comma-separated skills within each labelled skills line.
    in_skills = False
    for i, line in enumerate(output):
        if HEADINGS.fullmatch(line):
            in_skills = line.lower() in {"skills", "technical skills"}
        elif in_skills and ":" in line:
            label, values = line.split(":", 1)
            parts = [v.strip() for v in values.split(",")]
            parts.sort(key=lambda value: -relevance(value))
            output[i] = label + ": " + ", ".join(parts)
    return "\n".join(output), omitted
