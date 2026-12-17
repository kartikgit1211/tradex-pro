"""TRADEX PRO Market Surveillance Engine and Synthetic Manipulation Benchmark."""

from surveillance.detectors import SurveillanceAlert, SurveillanceEngine, SurveillanceRulesConfig
from surveillance.evaluation import (
    EXPERIMENTAL_DISCLAIMER,
    RuleEvaluationMetrics,
    SurveillanceBenchmarkReport,
    run_surveillance_benchmark,
)

__all__ = [
    "EXPERIMENTAL_DISCLAIMER",
    "RuleEvaluationMetrics",
    "SurveillanceAlert",
    "SurveillanceBenchmarkReport",
    "SurveillanceEngine",
    "SurveillanceRulesConfig",
    "run_surveillance_benchmark",
]
