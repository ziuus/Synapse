# ⚡ SYNAPSE
### **The Private Agentic Personal Assistant for High-Fidelity Workflows**

[![License: MIT](https://img.shields.io/badge/License-MIT-emerald.svg)](https://opensource.org/licenses/MIT)
[![Python: 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
[![Ollama: Local](https://img.shields.io/badge/Inference-Ollama-white.svg)](https://ollama.com)
[![UI: Antigravity](https://img.shields.io/badge/UI-Antigravity-68BA7F.svg)](#)

Synapse is a sophisticated, local-first experimental personal assistant designed for elite productivity. It leverages a **Council of Experts** architecture—a cluster of specialized Small Language Models (SLMs) orchestrated by a lightweight neural switcher—to provide coding, research, and OS-level automation directly on your machine.

---

## 🌌 Key Innovations

### 🧠 **Neural Archetypes**
Dynamic persona orchestration. Seamlessly switch between specialized cognitive profiles:
- **Software Engineer**: Precision logic and system architecture.
- **Deep Researcher**: Structured knowledge retrieval and synthesis.
- **Generalist**: Fluid daily task management and creative assistance.

### 🖼️ **Neural Canvas**
A spatial, side-by-side workspace for high-productivity synthesis. Generate, edit, and analyze in real-time within a dedicated neural layer while maintaining active link with your assistant.

### 🎯 **Council of Experts**
Zero-latency intent routing to specialized local nodes:
- **Chat Expert**: `phi3:mini` (General Logic)
- **Coding Expert**: `qwen2.5-coder:1.5b` (Engineering)
- **Vision Expert**: `moondream` (Visual Understanding)
- **Action Layer**: Native OS-level terminal and UI automation.

---

## 🏗️ Architecture

For the implemented local vector memory path, see [Memory architecture](MEMORY_ARCHITECTURE.md) and the [measured synthetic retrieval benchmark](MEMORY_BENCHMARK.md). This scope does not certify the full assistant or its privacy/security.

```mermaid
graph TD
    User([User Intent]) --> Switcher{Neural Switcher}
    Switcher --> |Coding| Engineer[Qwen 2.5 Coder]
    Switcher --> |General| Generalist[Phi-3 Mini]
    Switcher --> |Visual| Vision[Moondream]
    Engineer --> Kernel[Neural Kernel]
    Generalist --> Kernel
    Vision --> Kernel
    Kernel --> Action[Action Layer: OS Control]
    Kernel --> Canvas[Neural Canvas: Synthesis]
```

---

## 🛠️ Deployment

### Prerequisites
- **Python 3.11+**
- **[Ollama](https://ollama.com)** (Core Inference Engine)
- **Linux** (Primary Target) | macOS/Windows (WIP)

### Rapid Start
```bash
# Clone the Neural Repository
git clone https://github.com/ziuus/Synapse.git
cd Synapse

# Initialize Environment & Experts
bash install.sh

# Launch Unified Neural Link
python main.py --serve
```

### Local access and privacy limits

The bundled API, unified dashboard and legacy web interface bind to IPv4 loopback (127.0.0.1) by default: http://127.0.0.1:8000 and http://127.0.0.1:7860. The API only accepts the expected local Host values and, when a browser supplies an Origin, the local dashboard or dev UI origins on ports 8000 and 3000. These are browser boundary checks, **not authentication or authorization**. Other trusted processes on the same machine can still access the API; do not expose it through a reverse proxy, port forwarding, LAN or the public internet. Custom desktop webview origins have not been validated.

Chat/history and memory are ordinary local SQLite files without application-level encryption. Use appropriate OS account permissions and device encryption for sensitive records; do not assume encryption, isolation or secure deletion from this app. Built-in chat web search is off by default: ordinary chat, research/code or current-events wording, embedded slash commands and the old undocumented /research alias no longer trigger external search. To deliberately send a query outside your device, enter the existing manual command as a standalone single line, e.g. `/search local weather forecast`. Only that nonempty query (up to 512 characters) is sent to the search provider, not previous messages, retrieved memory or attachments. Do not include sensitive information. If retrieval fails or returns nothing, the chat visibly continues locally without retrieved sources. Local inference does not make every other optional or custom action offline. These defaults do not certify the full assistant or OS-level actions as safe.

## Search saved chats offline

From the Synapse repository, search your already saved local SQLite history without starting Ollama, the API, or the GUI:

```bash
python main.py --search-history "orchard" --session-id YOUR_SESSION_ID
python main.py --search-history "orchard" --all-sessions --history-role user --from-date 2026-12-24 --to-date 2026-12-31
python main.py --search-history - --all-sessions
```

Choose an exact session ID or explicitly opt into all existing sessions. The final example reads one search line from stdin to avoid putting the term in command-line arguments (input may still be echoed by your terminal). Search is literal and case-sensitive, not semantic or wildcard-based. Date bounds are inclusive, use the date part of the original stored timestamp, and do not infer or convert time zones. Results are JSON with message/session IDs, stored roles/timestamps and an excerpt of at most 320 characters, including matching text beyond stored NUL control characters. Control characters are escaped in the JSON output; parsed text still contains the original characters. Output may contain private chat text; do not paste it into untrusted services.

Use `--history-limit 20 --history-offset 20` for the next page, or `--history-db /path/to/your/existing/synapse.db` to choose another existing local history. Results sort newest stored timestamp first, then ascending message ID for deterministic ties; offsets can shift if history changes between pages. The command reads the canonical current records and ignores orphaned messages, never creates a missing DB or a second plaintext index, and has a best-effort local query time budget. It does not migrate legacy tables or claim encryption; the underlying SQLite connection is read-only, although SQLite may use normal locking/WAL sidecar files. Narrow the date range/session if a very large history times out. No web endpoint is added.

Run `python -m unittest discover -s tests -p 'test_history*.py' -v` for the fictional local database regressions, including Unicode and control-character excerpt integrity. See the [measured offline history-search benchmark](HISTORY_SEARCH_BENCHMARK.md) for 1K, 10K and 50K fictional-message histories.


---

## 📊 Technical Stack

| Layer | Technology |
|-------|------------|
| **Neural Kernel** | Python 3.11 / FastAPI |
| **Inference Engine** | Ollama (Local) |
| **Intelligence** | phi3, qwen2.5-coder, moondream |
| **Neural Dashboard** | Next.js 16 / React 19 |
| **Design System** | Antigravity Emerald Glow |
| **Motion Engine** | GSAP / Framer Motion |
| **Persistence** | Ordinary local SQLite files (no application-level encryption) |

---

## ⚙️ Configuration
Customize your assistant's neural cluster in `config/models.yaml`. Define custom personas, system prompts, and expert model mappings to suit your specific workflow.

---

## 🤝 Contribution
Synapse is open-source. We welcome contributions to the neural kernel, expert plugins, and UI enhancements.

## ⚖️ License
Distributed under the MIT License. See `LICENSE` for more information.

---
<p align="center">
  Built with ❤️ for the Private Intelligence Revolution.
</p>
