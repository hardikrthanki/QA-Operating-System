# MCP and RAG design

MCP and RAG become real in Stage 3. Stage 1 only reserves their folders, ports, and contracts.

## MCP

- Local tools are registered with a name, purpose, and permission class.
- Default permission is deny.
- A tool run records actor, tool name, project, decision, and timestamp in the audit ledger through core.
- Tools cannot read Credential Manager secrets unless a later approved policy says so.
- Tools cannot execute production targets.

## RAG

- Ingest approved project documents and imported specifications.
- Store chunks with project id, source id, file hash, and paragraph or line reference.
- Retrieval is project-scoped. One project never reads another project's index.
- Every retrieved passage returns the citation fields above.
- If a citation cannot be produced, the passage is not shown as grounded knowledge.

## Relationship to AI

Manual review and local Ollama remain the AI path. RAG supplies cited context. It does not approve requirements or declare a test passed.
