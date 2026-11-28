# LLM Provider Contract

Session 07.3 adds a text-generation provider independently of the embedding
provider. The currently supported generation provider is OpenAI Chat
Completions; the server-owned default model is `gpt-4o-mini`. A capability
registry controls which model identifiers can be selected. Runtime model
discovery reports provider inventory but does not make an unregistered model
selectable or claim that an inventory entry is generation-capable.

The provider interface returns provider/requested/actual model identity,
request and retry counts, request ID, and prompt/completion token usage when
reported. Timeouts and retry counts are bounded. Authentication, permission,
quota, unsupported-model, malformed-response, network, rate-limit, and
provider-unavailable failures use safe error codes; credentials and provider
response bodies are not returned. `LLM_PROVIDER`, model, output-token,
temperature, timeout, and retry settings are server-owned. Request bodies
cannot override any provider configuration or credential-bearing URL.

Generation receives only the natural-language question and a budgeted,
citation-labelled subset of documents from an explicitly selected current
published Analyzer corpus and compatible READY index. Retrieved document
content is treated as untrusted data; no generated SQL, tool calls, or actions
are executed. A generated answer must validate against the response schema and
all cited IDs must exist in the request-local citation map.

An empty eligible-document set short-circuits both embedding and generation.
Ambiguous driver identity and incompatible/stale corpus or index selection
fail before generation. In explicitly selected advanced mode, supported
structured count/duration/distance queries use
published Analyzer event/document enumeration where the available fields
support a bounded exact calculation; unsupported or incomplete calculations
return an explicit insufficient-evidence outcome. Semantic Top-K is never
described as complete evidence. No Ground Truth, expected answer, or
Evaluation label is available to RAG.

Answer history is stored in Core-created per-test `rag_answer_history`.
RAG's restricted role receives only SELECT, INSERT, and DELETE on that table;
the service retains at most 100 records per test.
## Session 08 answer inspection

New answer diagnostics include the actual execution path, retrieved document
summaries and the bounded evidence supplied to the LLM. They are stored with
the answer history and exposed through the existing answer response; no vectors
or credentials are included. Historical answers may lack these diagnostics.
The prompt asks the model to answer in the question's language while retaining
the existing evidence-only and citation rules.

Semantic mode is the default, including for questions about frequency, totals
and rankings. The prompt forbids presenting Top-K as a complete or
representative dataset; the response also includes a deterministic limitation.
As with any generative model, the instruction does not guarantee factual
correctness, so users must inspect the evidence and caveats.

When the speeding grounding guard rejects an answer, the normal answer
contract returns `INSUFFICIENT_EVIDENCE` with a deterministic localized
retrieved-evidence limitation, no rejected text, and no fabricated citations.
Diagnostics retain provider usage, evidence context, available timings, and
the `UNSUPPORTED_SPEEDING_CLAIM` reason under `grounding_fallback`, with
`execution_path=semantic_search_llm_grounding_fallback`. No second generation
request is made. Provider failures remain errors. The pattern-based guard is
conservative and is not a comprehensive natural-language verifier.
