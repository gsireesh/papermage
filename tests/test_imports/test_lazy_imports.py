"""`papermage.predictors` and `papermage.recipes` must import on a core install.

The concrete predictors need the optional `predictors` extras; they are imported on first access.
Each check runs in a fresh interpreter so modules imported by other tests don't interfere.
"""

import subprocess
import sys
import unittest

HEAVY = ("torch", "transformers", "smashed", "layoutparser")


def _run(code: str) -> str:
    return subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True).stdout


class TestLazyImports(unittest.TestCase):
    def test_base_predictor_import_is_light(self):
        out = _run(
            "import sys\n"
            "from papermage.predictors import BasePredictor\n"
            "from papermage.recipes.recipe import Recipe\n"
            f"print([m for m in {HEAVY!r} if m in sys.modules])"
        )
        self.assertEqual(out.strip(), "[]")

    def test_lazy_names_are_listed(self):
        import papermage.predictors as predictors
        import papermage.recipes as recipes

        for module in (predictors, recipes):
            self.assertTrue(set(module.__all__) <= set(dir(module)))

    def test_unknown_name_raises_attribute_error(self):
        import papermage.predictors as predictors

        with self.assertRaises(AttributeError):
            predictors.NotAPredictor
