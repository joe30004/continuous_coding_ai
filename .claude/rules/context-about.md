## Context efficiency

- Prefer the smallest relevant context. Do not load unrelated skills, files, logs, or tool documentation.
- For repository investigations, use CodeGraph or targeted reads before broad searches.
- Delegate only when the task is genuinely parallel or broad.
- Require subagents to return concise conclusions with file:line evidence; do not forward full transcripts, prompts, database rows, or logs.
- After a fact is confirmed, summarize it once and refer to the summary instead of repeating the evidence.
- When a task is diagnostic, report findings and stop; do not modify files unless requested.
- Before adding a skill or agent, check whether its scope is relevant to the task.

## Context and output limits

- Never print an entire large file, log, JSON response, database dump, or build artifact.
- For logs, use targeted searches, `tail -n 200`, or small line ranges.
- For source files, inspect only relevant functions or line ranges.
- Do not output images as base64 or data URLs.
- Do not read binary files into the conversation.
- For large JSON, use `jq` to select only necessary fields.
- Before a long task phase ends, update `HANDOFF.md` with current status,
  decisions, modified files, unresolved issues, and next steps.
