---
name: dblp-mcp
description: >-
  Autonomously search, verify, and export computer science academic literature and BibTeX entries
  using the local `mcp-dblp` MCP server. Activate this skill whenever proposing or revising a new
  research plan/method/architecture (especially after advisor discussions), surveying related work
  in security, programming languages, compilers, or software engineering, verifying paper titles,
  authors, or venues, or generating `.bib` bibliography files.
---

# Local DBLP Literature Survey & BibTeX Skill (`mcp-dblp`)

Use the local `mcp-dblp` MCP server proactively to ground research proposals in established literature (avoiding over-engineered designs) and to verify/export authentic DBLP bibliographic records.

## When to Activate Autonomously

1. **Before proposing a new research scheme or representation**: Especially after advisor feedback or direction pivots, survey how existing papers in security (`IEEE S&P`, `USENIX Security`, `CCS`, `NDSS`), PL/Compilers (`PLDI`, `POPL`, `OOPSLA`, `ASPLOS`, `CGO`), Systems (`SOSP`, `OSDI`), and SE (`ICSE`, `FSE`, `ASE`, `ISSTA`) formulate, decompose, or generalize similar problems.
2. **When checking or citing specific papers, authors, or venues**: Verify exact titles, publication venues, years, and DBLP keys rather than relying on memory.
3. **When creating or updating `.bib` files**: Export DBLP's official BibTeX records directly instead of hand-writing BibTeX entries.

## How to Call `mcp-dblp` Tools

`mcp-dblp` tools are **lazy-loaded MCP tools**. Invoke them via `call_mcp_tool` with `ServerName: "mcp-dblp"` (tool schemas reside in `~/.gemini/antigravity/mcp/mcp-dblp/*.json`):

- **`search`**: Keyword and field-prefixed search across the local DBLP index.
  - Arguments: `{"query": "...", "max_results": 10, "year_from": 2015, "year_to": ..., "venue_filter": "..."}`
- **`fuzzy_title_search`**: Title similarity search when an exact or partial paper title is known.
  - Arguments: `{"title": "...", "similarity_threshold": 0.7, "max_results": 10}`
- **`get_author_publications`**: List publications of a specific researcher (supports DBLP 4-digit disambiguation suffixes such as `"Zhendong Su 0001"`).
  - Arguments: `{"author_name": "...", "similarity_threshold": 0.8, "year_from": ...}`
- **`get_venue_info`**: Look up exact DBLP venue abbreviations/acronyms before applying `venue_filter`.
  - Arguments: `{"venue_name": "..."}`
- **`add_bibtex_entry`** & **`export_bibtex`**: Collect verified `dblp_key` records under unique `citation_key` names and write them out to an absolute `.bib` path.

## Query Syntax Rules & Critical Pitfalls

1. **Avoid `or` mixed with `AND` terms (`or` has lowest precedence, no parentheses)**:
   - In `mcp-dblp`, `title:vulnerability title:specification or title:signature` parses as `(title:vulnerability AND title:specification) OR title:signature`, flooding results with unrelated `signature` papers.
   - **Best practice**: Issue **5–10 focused conjunctive `search` calls in parallel** (there is no rate limit on local DBLP queries) instead of chaining `or` clauses.
2. **Field prefixes bind to a single token or quoted phrase only**:
   - `author:`, `title:`, `venue:`, and `year:` apply **only** to the next word or `"quoted phrase"`. Write `title:code title:property title:graphs`, not `title:code property graphs`.
3. **Inspect the `Matched:` line and choose peer-reviewed versions**:
   - Verify that author surnames matched as actual authors (not title words or given names) and reject `prefix match only` noise.
   - When both an arXiv preprint (`CoRR`) and a peer-reviewed conference/journal version exist in DBLP, prefer the formal conference/journal record unless only a `CoRR` record exists.
4. **Combine `mcp-dblp` with `search_web` for method details**:
   - `mcp-dblp` indexes bibliographic metadata (titles, authors, venues, years, keys, BibTeX), not full paper abstracts or PDFs. Once `mcp-dblp` identifies relevant papers, run targeted `search_web` queries with exact titles/authors when deeper methodological details are needed.
5. **Never fabricate BibTeX**:
   - Always call `add_bibtex_entry(dblp_key=..., citation_key=...)` (can run in parallel) followed by `export_bibtex(path="/absolute/path/to/output.bib")`. Note that `export_bibtex` clears the session collection after writing.
