#!/usr/bin/env python3
"""
Synapse v1.0 — The connection between you and the right intelligence.

Usage:
  python main.py             → CLI mode
  python main.py --web       → Web UI (127.0.0.1:7860)
  python main.py --status    → System status check
  python main.py --benchmark → Run switcher accuracy benchmark
"""

import sys
import argparse


def check_status():
    from core.model_manager import ModelManager
    from core.config_validator import validate
    manager = ModelManager()
    try:
        config = validate()
        print(f"\n── Synapse v1.0 Status ─────────────────")
        print(f"  Config         : ✓ valid ({len(config['models'])} models)")
    except Exception as e:
        print(f"  Config         : ✗ {e}")

    s = manager.status()
    print(f"  Ollama         : {'✓ running' if s['ollama_running'] else '✗ not running  ← run: ollama serve'}")
    print(f"  Active model   : {s['current_model'] or 'none'}")
    print(f"  Installed      : {len(s['installed_models'])} model(s)")
    for m in s["installed_models"]:
        print(f"    • {m}")
    print(f"────────────────────────────────────────\n")


def main():
    parser = argparse.ArgumentParser(description="Synapse v1.0")
    parser.add_argument("--serve",     action="store_true", help="Launch Unified System (API + GUI)")
    parser.add_argument("--web",       action="store_true", help="Launch Legacy Web UI")
    parser.add_argument("--api",       action="store_true", help="Launch FastAPI Backend")
    parser.add_argument("--status",    action="store_true", help="System status")
    parser.add_argument("--benchmark", action="store_true", help="Benchmark switcher accuracy")
    from interfaces import history_search
    history_search.add_arguments(parser)
    args = parser.parse_args()

    if args.search_history is not None:
        if any((args.status, args.benchmark, args.serve, args.api, args.web)):
            parser.error("history search cannot be combined with launch or model modes")
        return history_search.run(args)
    if history_search.has_filters(args):
        parser.error("history filters require --search-history")

    from core.logger import get_logger
    log = get_logger("synapse")
    from interfaces.local_access import run_api, run_legacy_web
    log.info("Synapse starting")

    if args.status:
        check_status()
    elif args.benchmark:
        from tools.benchmark import run_benchmark
        run_benchmark()
    elif args.serve:
        log.info("Starting Synapse Unified System at http://127.0.0.1:8000")
        print("\n⚡ SYNAPSE UNIFIED SYSTEM ACTIVE")
        print("🌍 Access Neural Dashboard → http://127.0.0.1:8000")
        run_api(reload=False)
    elif args.api:
        log.info("Starting Synapse API at http://127.0.0.1:8000")
        print("⚡ Synapse API Engine → http://127.0.0.1:8000")
        run_api(reload=True)
    elif args.web:
        from interfaces.webui import build_ui
        log.info("Starting Web UI at http://127.0.0.1:7860")
        print("⚡ Synapse Web UI → http://127.0.0.1:7860")
        run_legacy_web(build_ui)
    else:
        from interfaces.cli import run_cli
        run_cli()


if __name__ == "__main__":
    sys.exit(main())
