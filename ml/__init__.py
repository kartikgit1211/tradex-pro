"""Time-Aware ML Analytics Module (Stretch Phase 9)."""

from ml.pipeline import (
    FEATURE_NAMES,
    ML_EDUCATIONAL_DISCLAIMER,
    SUPPORTED_MODELS,
    TimeAwareMLResult,
    build_causal_feature_matrix,
    train_and_evaluate_time_aware_model,
)

__all__ = [
    "FEATURE_NAMES",
    "ML_EDUCATIONAL_DISCLAIMER",
    "SUPPORTED_MODELS",
    "TimeAwareMLResult",
    "build_causal_feature_matrix",
    "train_and_evaluate_time_aware_model",
]
