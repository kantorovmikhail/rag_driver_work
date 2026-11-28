# Versioned Vector Retrieval Input Contract

Session 07.2 implements retrieval without prompt construction or an LLM. Each
request names a test, published corpus, and compatible READY embedding index;
the endpoint rejects stale or incompatible selections rather than substituting
another index.

Every retrieval operation must specify the test UUID, current dataset
revision, an explicitly selected published Analyzer corpus, and an embedding
index whose identity matches that corpus, revision, driver-identity snapshot,
provider/model/version, dimensions, and input-construction policy/version.
Stale or incompatible indexes must be rejected, never silently substituted.

The implemented request includes a natural-language query, bounded Top-K, and
optional exact driver UUID, document type, evidence-quality, and timezone-aware
date filters. Known driver references and codes are resolved against Core's
scoped nonprivileged driver directory; ambiguous matches and detected explicit
unknown references require clarification. Semantic mode does not infer dates
or document types; advanced mode retains deterministic interpretation.
The server embeds only the query with the selected index's
provider/model/dimensions and applies mandatory metadata filters before Top-K.
Responses include source references, checksums, cosine distance and its
`1 - distance` similarity conversion, and retrieval diagnostics. No raw vectors
or ground-truth data are exposed or used.

Cosine distance is lower-is-closer. Similarity is explicitly calculated as one
minus distance and is not calibrated confidence. Top-K retrieval cannot
guarantee complete counts, totals, durations, or event enumeration; these
require a separately scoped structured-evidence/aggregation layer.
