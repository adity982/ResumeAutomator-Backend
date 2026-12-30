# Resume selection and profile evidence

`POST /api/v1/ai/tailor` accepts `bullet_limit` (1–4), `focus` (balanced/backend/ai_rag/new_grad), reviewed project evidence IDs and reviewed career evidence IDs. Role token overlap is weighted three times focus overlap. Selection preserves source claim wording and job chronology, ranks bullets within entries and prunes only unambiguous project blocks. Omitted content is reported; the source remains available. This baseline does not perform an LLM rewrite or guarantee relevance quality.

Resume PDF export defaults to an actual one-page check at 11, 10.5 or 10 pt with Unicode selectable text. Overflow is rejected without truncation. DOCX pagination is editor-dependent. No ATS score or universal parser compatibility is promised.

`POST /api/v1/profiles/preview` is authenticated and preview-only. LinkedIn CSV input supports Positions and Certifications column schemas; candidates are unreviewed. Codeforces queries only its fixed official API URL with a validated handle and timeout; valid unrated profiles return no invented achievement. Other coding providers return validated links for manual evidence. The existing evidence endpoints persist selected facts privately, and tailoring rejects unreviewed or cross-user evidence IDs. Self-attestation does not verify profile ownership or credential validity.

Real provider access and ownership checks remain necessary before offering connection badges. Never collect provider passwords or session cookies. Production deployment remains separately gated.
