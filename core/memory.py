import heapq
import json
import sqlite3
import numpy as np
from pathlib import Path
import requests
from contextlib import closing

def _unit_vector(value, expected_shape=None):
    """Return a finite one-dimensional unit vector or None."""
    try:
        vector = np.asarray(value, dtype=np.float64)
        if (vector.ndim != 1 or not vector.size
                or (expected_shape is not None and vector.shape != expected_shape)
                or not np.isfinite(vector).all()):
            return None
        with np.errstate(over="ignore", invalid="ignore", under="ignore"):
            norm = np.linalg.norm(vector)
        if not np.isfinite(norm) or norm <= 0:
            return None
        return vector / norm
    except (ValueError, TypeError, OverflowError):
        return None


class VectorMemory:
    def __init__(self, db_path="data/synapse.db"):
        self.db_path = db_path
        self.init_vector_db()

    def init_vector_db(self):
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute('''
            CREATE TABLE IF NOT EXISTS embeddings (
                message_id TEXT PRIMARY KEY,
                vector TEXT,
                FOREIGN KEY (message_id) REFERENCES messages (id)
            )
        ''')
        conn.commit()
        conn.close()

    def get_embedding(self, text, model="nomic-embed-text"):
        try:
            res = requests.post("http://localhost:11434/api/embeddings", 
                                json={"model": model, "prompt": text})
            if res.status_code == 200:
                return res.json()["embedding"]
        except Exception as e:
            print(f"Embedding error: {e}")
        return None

    def store(self, message_id, text):
        embedding = self.get_embedding(text)
        unit = _unit_vector(embedding)
        if unit is None:
            return

        # Keep the original finite values and skip invalid replacements.
        vector = np.asarray(embedding, dtype=np.float64).tolist()
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("INSERT OR REPLACE INTO embeddings (message_id, vector) VALUES (?, ?)",
                         (message_id, json.dumps(vector, allow_nan=False)))
            conn.commit()

    def search(self, query_text, limit=3):
        if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
            return []
        query_vec = _unit_vector(self.get_embedding(query_text))
        if query_vec is None:
            return []

        # Keep only the requested best rows and stream the SQLite cursor.
        # The secondary key preserves the previous stable sort's order for
        # equal scores (SQL message ID order), including cutoff ties.
        top = []
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT m.*, e.vector FROM messages m JOIN embeddings e ON m.id = e.message_id ORDER BY m.id"
            )
            for order, row in enumerate(rows):
                try:
                    vec = _unit_vector(json.loads(row["vector"]), query_vec.shape)
                except (ValueError, TypeError):
                    continue
                if vec is None:
                    continue
                similarity = float(np.dot(query_vec, vec))
                # Unit-vector dot products are finite; scalar clipping avoids
                # allocating a NumPy array for every similarity.
                if similarity > 1.0:
                    similarity = 1.0
                elif similarity < -1.0:
                    similarity = -1.0
                key = (similarity, -order)
                if len(top) < limit:
                    heapq.heappush(top, (*key, row["content"], row["role"]))
                elif key > top[0][:2]:
                    heapq.heapreplace(top, (*key, row["content"], row["role"]))

        return [{"content": content, "role": role, "similarity": similarity}
                for similarity, _, content, role in sorted(top, reverse=True)]
