"""Recipes.

Recipes are imported on first access: ``CoreRecipe`` needs the optional ``predictors`` extras,
and importing ``papermage.recipes.recipe.Recipe`` (to write your own) should not require them.
"""

import importlib
from typing import TYPE_CHECKING

_LAZY = {
    "CoreRecipe": "papermage.recipes.core_recipe",
    "TextRecipe": "papermage.recipes.text_recipe",
    "MinimalTextImageRecipe": "papermage.recipes.minimal_pdf_recipe",
    "MinimalTextOnlyRecipe": "papermage.recipes.minimal_pdf_recipe",
}

if TYPE_CHECKING:
    from papermage.recipes.core_recipe import CoreRecipe
    from papermage.recipes.minimal_pdf_recipe import (
        MinimalTextImageRecipe,
        MinimalTextOnlyRecipe,
    )
    from papermage.recipes.text_recipe import TextRecipe


def __getattr__(name: str):
    if name in _LAZY:
        value = getattr(importlib.import_module(_LAZY[name]), name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(list(globals()) + list(_LAZY))


__all__ = ["CoreRecipe", "TextRecipe", "MinimalTextImageRecipe", "MinimalTextOnlyRecipe"]
