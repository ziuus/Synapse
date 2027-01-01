# Vector memory architecture (implemented local module)

This is a source-backed diagram of `core/memory.py` at streaming revision `f71aced367c8831e68a29edc4be1e71fe9ea562e` (memory module Git blob `2d2d34948b6a9ab5b3d569ec7b099f279646054e`). It does not certify the complete Synapse assistant, inference services, desktop actions, privacy or deployment.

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
    N --> J["Stream JOIN cursor in message-ID order"]
    DB --> J
    J --> R["Parse vector JSON; validate shape/finite values; normalize"]
    R --> D["Clipped cosine dot product"]
    D --> K["Bounded top-k heap<br/>similarity + stable SQL position"]
    K --> T["Sort retained k"]
    T --> O["Return content, role, similarity list"]
```

| Boundary | Implemented behavior |
|---|---|
| Storage setup | `VectorMemory(db_path)` creates the `embeddings` table if absent. It references the caller's `messages` table, which this module does not create. |
| Store path | `store` calls `get_embedding`, validates the vector using `_unit_vector`, and stores the original numeric vector as JSON keyed by message ID. The benchmark does not invoke this provider-dependent path. |
| Default embedding method | `get_embedding` is a local HTTP request in this source. Its service/model latency, response quality, credentials and provider behavior were not tested. The benchmark overrides only the query embedding method with a deterministic fictional vector and installs an inert requests module that rejects any attempted HTTP call. |
| Search path | The actual `search` method validates a positive integer limit, retrieves the query vector, opens SQLite, streams joined message/embedding rows in message-ID order, parses vectors, validates vector shape and finite/nonzero norm, normalizes, computes clipped cosine similarity and retains only the best k in a heap with SQL order as the tie-breaker, then sorts the retained rows descending. It returns top-k content, role and similarity. |
| Cost/limits | The exact scan still reads and decodes every joined vector. The heap retains at most k candidates, plus each transient row/vector; no persistent cache or schema change. Heap updates cost O(log k) and final retained sort O(k log k); SQLite and NumPy may have their own allocations. There is no approximate-nearest-neighbor index. See the measured [paired streaming benchmark](MEMORY_STREAMING_BENCHMARK.md) for bounded-fixture timing and memory, not a whole-app or arbitrary-limit guarantee. |

The [historic retrieval benchmark](MEMORY_BENCHMARK.md) and [current-source paired comparison](MEMORY_STREAMING_BENCHMARK.md) use explicit temporary SQLite files with fictional data. They evaluate the real search arithmetic and database path, not the whole application's memory storage/security policy, provider calls, desktop actions, installation or real-world relevance.
