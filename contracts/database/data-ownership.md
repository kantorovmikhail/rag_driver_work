# Data Ownership

| Data | Owner | Allowed readers |
|---|---|---|
| Core test/job/lock metadata | Core | Core, authorized infrastructure tools |
| Synthetic users and raw GPS | Generator | Core GPS visualization, Core driver directory, Generator, Analyzer, RAG, Evaluation identity mapping |
| Ground truth | Generator | Generator, Evaluation |
| Route snapshots | Generator | Generator, Core metadata readers, routing consumers |
| Derived movement/events/chunks | Analyzer | Analyzer, RAG |
| Embeddings, vector cache, and embedding-run/index records | RAG (Core controls lifecycle publication) | RAG; Core control-plane APIs |
| Evaluation reports | Evaluation | Evaluation, Core reporting API |

Database roles must prevent Analyzer and RAG from selecting ground truth,
generation-run configuration, and other privileged metadata. Analyzer receives
explicit `SELECT` grants only on the five nonprivileged `users` identity fields,
`location_history`, and its published Analyzer result tables. RAG receives explicit `SELECT` grants on `users`, `location_history`, and the
published semantic corpus, document, and active-selection tables;
Evaluation receives `users`, `generation_runs`, and `ground_truth_events`.
Core creates and migrates RAG's per-test embedding tables. The `rag_runtime`
login inherits the narrow `rag` role: it cannot read Core job tables or
ground-truth data, and it cannot modify embedding-run/index lifecycle metadata.
It can read published source documents, read run/index metadata, and write
only vectors/cache rows. RAG coordinates jobs and atomically publishes
completed indexes through Core's lease-fenced REST API.
Generator's runtime login receives read-only source access and publishes through
the Core API. Core owns driver-code allocation and identity schema migration.
Analyzer and RAG may read only the five nonprivileged identity fields (`id`,
`first_name`, `last_name`, `display_name`, `driver_code`) and raw observations;
they cannot modify identity records. The Core-owned publication operation validates the active
job, owner, lease, cancellation state, dataset revision, and current identity
checksum before atomically inserting run results, corpus documents, and the
initial active-corpus pointer. Previous published runs remain available after
source replacement and are marked stale by revision/checksum comparison. API
boundaries must repeat the
ground-truth restriction. Core's GPS display returns only raw observations for
the active revision; it does not reconstruct or expose ground truth.
