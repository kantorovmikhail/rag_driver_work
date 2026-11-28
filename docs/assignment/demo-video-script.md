# Demo video script (2–3 minutes)

**Owner action:** Record the screen and voice manually, then add the video link
to the root README. Prepare a ready FINAL_DEMO corpus and compatible index
before recording. Semantic questions make paid provider requests; check network,
credentials and budget. Results may vary, so show the actual answer and
limitations rather than promising a specific response.

| Time | Screen action | Narration |
|---|---|---|
| 0:00–0:20 | Open the Core dashboard. Show FINAL_DEMO and its ready state. | “This educational assistant explores synthetic truck GPS history. Core coordinates independent generation, analysis and retrieval components.” |
| 0:20–0:40 | Open Generator and show **Start generation**, route and sampling controls; do not start a job. Open Analyzer, select FINAL_DEMO and show the published analysis and strategy. | “Generator creates GPS observations; Analyzer derives movements, stops, trips and geographic evidence. These are estimates, not verified legal events.” |
| 0:40–0:55 | Open RAG **Embedding indexes**, select FINAL_DEMO and show the current published collection and ready index. Do not select **Create vector index**. | “Published event-based documents were embedded and stored in PostgreSQL with pgvector. This existing index has 1,404 documents.” |
| 0:55–1:35 | Open **RAG Assistant**, select FINAL_DEMO and **Open dataset**. In **Advanced settings**, retain **Semantic search (recommended)**, select the current source if necessary and leave Top-K at 5. Enter “С какой скоростью двигался водитель DR-003?” and select **Ask Assistant**. Expand **Sources** and **How this answer was generated**. | “The question is embedded, relevant evidence is retrieved, and the language model answers using a bounded context. Sources and diagnostics explain what was actually used.” |
| 1:35–2:05 | Ask “Какие поездки совершил водитель DR-001?” in semantic mode and inspect the returned evidence or limitation. | “A different question retrieves potentially different evidence. Semantic top-K results are not a complete scan of the dataset.” |
| 2:05–2:35 | Optional: in **Question processing**, choose **Deterministic interpretation and calculations**; ask “Кто из водителей чаще превышал скорость?” Show the structured path and evidence limitation. | “This supported comparison uses deterministic aggregation. The selected published evidence contains no detected possible-speeding events. That does not prove that no speeding occurred or that drivers complied with limits.” |
| 2:35–2:50 | Return to source and limitation details. | “GPS displacement, incomplete map matching and missing road limits constrain the answer. Citations are evidence to inspect, not guarantees of correctness.” |

If a semantic answer reports insufficient evidence or a provider error, show
that honestly. Do not present movement-only documents as speeding events.
Visual and accessibility acceptance are manual owner checks.
