"""Predictors.

Only ``BasePredictor`` is imported eagerly. The concrete predictors need the optional
``predictors`` extras (torch, transformers, smashed, layoutparser models, ...), so they are
imported on first access. ``from papermage.predictors import BasePredictor`` therefore works on
a core install.
"""

import importlib
from typing import TYPE_CHECKING

from papermage.predictors.base_predictors.base_predictor import BasePredictor

_LAZY = {
    "HFBIOTaggerPredictor": "papermage.predictors.base_predictors.hf_predictors",
    "LPEffDetPubLayNetBlockPredictor": "papermage.predictors.block_predictors",
    "LPEffDetFormulaPredictor": "papermage.predictors.formula_predictors",
    "PysbdSentencePredictor": "papermage.predictors.sentence_predictors",
    # "APISpanQAPredictor": "papermage.predictors.span_qa_predictors",
    "HFWhitspaceTokenPredictor": "papermage.predictors.token_predictors",
    "IVILATokenClassificationPredictor": "papermage.predictors.vila_predictors",
    "SVMWordPredictor": "papermage.predictors.word_predictors",
}

if TYPE_CHECKING:
    from papermage.predictors.base_predictors.hf_predictors import HFBIOTaggerPredictor
    from papermage.predictors.block_predictors import LPEffDetPubLayNetBlockPredictor
    from papermage.predictors.formula_predictors import LPEffDetFormulaPredictor
    from papermage.predictors.sentence_predictors import PysbdSentencePredictor
    from papermage.predictors.token_predictors import HFWhitspaceTokenPredictor
    from papermage.predictors.vila_predictors import IVILATokenClassificationPredictor
    from papermage.predictors.word_predictors import SVMWordPredictor


def __getattr__(name: str):
    if name in _LAZY:
        value = getattr(importlib.import_module(_LAZY[name]), name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(list(globals()) + list(_LAZY))


__all__ = [
    "HFBIOTaggerPredictor",
    "IVILATokenClassificationPredictor",
    "HFWhitspaceTokenPredictor",
    "SVMWordPredictor",
    "PysbdSentencePredictor",
    "LPEffDetPubLayNetBlockPredictor",
    "LPEffDetFormulaPredictor",
    # "APISpanQAPredictor",
    "BasePredictor",
]
