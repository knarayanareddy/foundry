"""Private eval harness — frozen cases, hidden checks, pass@1 per harness.

    python3 -m factory.evals                    # score every case, compare baseline
    python3 -m factory.evals --json             # machine-readable
    python3 -m factory.evals --candidate DIR    # A/B against fresh evidence
    python3 -m factory.evals --digest RUN_DIR   # authoring: the fixture digest
"""
from .case import SPEC_VERSION, CaseError, EvalCase, digest_run, load_case, load_cases
from .cli import main
from .score import FAIL, PASS, SKIP, CaseResult, Check, aggregate, delta, score_case

__all__ = ["SPEC_VERSION", "CaseError", "EvalCase", "CaseResult", "Check", "FAIL", "PASS",
           "SKIP", "aggregate", "delta", "digest_run", "load_case", "load_cases", "main",
           "score_case"]
