# Vector memory architecture (implemented local module)

This is a source-backed diagram of `core/memory.py` at the reviewed memory revision. It does not certify the complete Synapse assistant, inference services, desktop actions, privacy or deployment.

```mermaid
flowchart TD
    C["Caller supplies database path"] --> M["VectorMemory constructor<br/>initialize embeddings table"]
    M --> W["store(message_id, text)"]
    M --> S["search(query_text, limit)"]
    W --> WE["get_embedding"]
    S --> Q["validate limit, get_embedding"]
    E["Default embedding method<br/>local HTTP service (not benchmarked)"] -.-> WE
    E -.-> Q
    F["Benchmark: synthetic query vector;<br/>HTTP import stub blocks requests"] -.-> Q
    WE --> V["Validate finite 1-D nonzero vector"]
    V --> I["Store original JSON vector by message ID"]
    Q --> N["Validate and normalize query vector"]
    I --> DB["SQLite embeddings + caller's messages table"]
    N --> J["Fetch JOIN rows ordered by message ID"]
    DB --> J
    J --> R["Parse vector JSON; validate shape/finite values; normalize"]
    R --> D["Clipped cosine dot product"]
    D --> K["Sort similarity descending, take top k"]
    K --> O["Return content, role, similarity list"]
```

| Boundary | Implemented behavior |
|---|---|
| Storage setup | `VectorMemory(db_path)` creates the `embeddings` table if absent. It references the caller's `messages` table, which this module does not create. |
| Store path | `store` calls `get_embedding`, validates the vector using `_unit_vector`, and stores the original numeric vector as JSON keyed by message ID. The benchmark does not invoke this provider-dependent path. |
| Default embedding method | `get_embedding` is a local HTTP request in this source. Its service/model latency, response quality, credentials and provider behavior were not tested. The benchmark overrides only the query embedding method with a deterministic fictional vector and installs an inert requests module that rejects any attempted HTTP call. |
| Search path | The actual `search` method validates a positive integer limit, retrieves the query vector, opens SQLite, fetches joined message/embedding rows in message-ID order, parses vectors, validates vector shape and finite/nonzero norm, normalizes, computes clipped cosine similarity and sorts descending. It returns top-k content, role and similarity. |
| Cost/limits | This implementation reads matching rows and sorts candidate scores; there is no vector index or approximate-nearest-neighbor index in this module. It materializes rows/results. CPU/memory and real model behavior are not inferred from the wall-time benchmark. |

The [retrieval benchmark](MEMORY_BENCHMARK.md) uses explicit temporary SQLite files with fictional data. It evaluates the real search arithmetic and database path, not the whole application's memory storage/security policy, provider calls, desktop actions, installation or real-world relevance.
