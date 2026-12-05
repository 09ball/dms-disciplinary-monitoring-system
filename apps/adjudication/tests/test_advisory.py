import json
import tempfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from adjudication.advisory import (
    AdvisoryInput,
    ModelUnavailable,
    clear_model_cache,
    load_advisory_model,
    recommend,
    train_advisory_model,
    training_rows,
)
from adjudication.rulebook import Rulebook, get_rulebook


class AdvisoryTrainingTests(SimpleTestCase):
    def setUp(self):
        clear_model_cache()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addCleanup(clear_model_cache)

    def test_training_generates_every_validated_profile_from_the_rulebook(self):
        rows = training_rows()
        self.assertEqual(len(rows), 528)
        self.assertEqual(
            {(row["recurrence"], row["year_level"]) for row in rows},
            {(r, y) for r in range(11) for y in (1, 2, 3, 4)},
        )
        self.assertTrue(all(row["sanction_class"] in {"WARNING", "COMMUNITY_SERVICE", "SUSPENSION", "DISMISSAL"} for row in rows))

    def test_training_is_reproducible_and_fits_the_rulebook(self):
        first = self.root / "first.joblib"
        second = self.root / "second.joblib"
        meta1 = train_advisory_model(first)
        meta2 = train_advisory_model(second)
        self.assertEqual(meta1, meta2)
        self.assertEqual(meta1["rulebook_version"], get_rulebook().version)
        self.assertEqual(meta1["training_profile_count"], 528)
        self.assertEqual(meta1["training_agreement"], 1.0)

        loaded = load_advisory_model(first)
        rows = training_rows()
        features = [
            {field: row[field] for field in ("category", "severity", "recurrence", "year_level")}
            for row in rows
        ]
        predictions = list(loaded.model.predict(features))
        self.assertEqual(predictions, [row["sanction_class"] for row in rows])


class RecommendationTests(SimpleTestCase):
    def setUp(self):
        clear_model_cache()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.model_path = self.root / "model.joblib"
        train_advisory_model(self.model_path)
        self.addCleanup(clear_model_cache)

    def recommend(self, **overrides):
        values = {"category": "CD", "severity": "MINOR", "recurrence": 0, "year_level": 2}
        values.update(overrides)
        return recommend(AdvisoryInput(**values), model_path=self.model_path)

    def test_a_model_recommendation_is_available_with_version_and_explainable_trace(self):
        result = self.recommend()
        self.assertTrue(result.available)
        self.assertEqual(result.model_version, load_advisory_model(self.model_path).metadata["model_version"])
        self.assertEqual(result.recommended_sanction, "WARNING")
        self.assertFalse(result.conflict)
        trace = result.to_trace()
        json.dumps(trace)
        self.assertEqual(trace["input"]["recurrence"], 0)
        self.assertIn("decision_path", trace["model"]["trace"])
        self.assertNotIn("confidence", trace["model"]["trace"])
        self.assertEqual(trace["rulebook"]["baseline_sanction"], "WARNING")

    def test_the_same_input_produces_the_same_trace(self):
        self.assertEqual(self.recommend().to_trace(), self.recommend().to_trace())

    def test_out_of_domain_recurrence_withholds_the_model_but_keeps_the_baseline(self):
        result = self.recommend(recurrence=11)
        self.assertFalse(result.available)
        self.assertIn("outside the model's validated domain", result.reason)
        self.assertEqual(result.recommended_sanction, "SUSPENSION")
        self.assertEqual(result.baseline_sanction, "SUSPENSION")

    def test_a_stale_artifact_is_reported_unavailable_not_used(self):
        import joblib

        stale = self.root / "stale.joblib"
        artifact = joblib.load(self.model_path)
        artifact["metadata"]["rulebook_version"] = "0.0.1"
        joblib.dump(artifact, stale)
        clear_model_cache()
        result = recommend(
            AdvisoryInput(category="CD", severity="MINOR", recurrence=0, year_level=2),
            model_path=stale,
        )
        self.assertFalse(result.available)
        self.assertIn("retrain", result.reason)
        self.assertEqual(result.recommended_sanction, "WARNING")

    def test_a_corrupt_artifact_is_unavailable_and_never_stops_the_baseline(self):
        corrupt = self.root / "corrupt.joblib"
        corrupt.write_text("not a model", encoding="utf-8")
        clear_model_cache()
        result = recommend(
            AdvisoryInput(category="CD", severity="MINOR", recurrence=0, year_level=2),
            model_path=corrupt,
        )
        self.assertFalse(result.available)
        self.assertIn("could not be read", result.reason)
        self.assertEqual(result.baseline_sanction, "WARNING")

    def test_a_conflicting_suggestion_outside_the_limits_is_shown_but_non_actionable(self):
        with mock.patch(
            "adjudication.advisory._predict_with_trace",
            return_value=("DISMISSAL", []),
        ):
            result = self.recommend()
        self.assertTrue(result.available)
        self.assertTrue(result.conflict)
        self.assertEqual(result.predicted_sanction, "DISMISSAL")
        self.assertEqual(result.recommended_sanction, "DISMISSAL")
        self.assertFalse(result.actionability["actionable"])
        self.assertEqual(result.actionability["kind"], "non_actionable")
        self.assertNotIn("DISMISSAL", {o["sanction_class"] for o in result.permitted_outcomes})

    def test_a_conflicting_suggestion_inside_the_guided_range_names_the_justification_needed(self):
        with mock.patch(
            "adjudication.advisory._predict_with_trace",
            return_value=("COMMUNITY_SERVICE", []),
        ):
            result = self.recommend()
        self.assertTrue(result.conflict)
        self.assertTrue(result.actionability["actionable"])
        self.assertEqual(result.actionability["kind"], "guided")
        self.assertIn("Circumstances:", result.actionability["reason"])


class RulebookOnlyTests(SimpleTestCase):
    def test_a_missing_artifact_returns_the_rulebook_baseline(self):
        clear_model_cache()
        with tempfile.TemporaryDirectory() as tmp:
            result = recommend(
                AdvisoryInput(category="AI", severity="MAJOR", recurrence=0, year_level=1),
                model_path=Path(tmp) / "absent.joblib",
            )
        self.assertFalse(result.available)
        self.assertEqual(result.recommended_sanction, "WARNING")
        self.assertEqual(result.model_version, "unavailable")

    def test_rulebook_public_code_lists_are_exposed_for_validation(self):
        rb = get_rulebook()
        self.assertIn("CD", rb.category_codes)
        self.assertIn("GRAVE", rb.severity_codes)
        self.assertIn("WARNING", rb.sanction_class_codes)
        self.assertEqual({c["code"] for c in rb.circumstances}, set(rb.circumstance_codes))

    def test_a_rulebook_with_a_changed_version_is_a_mismatch(self):
        with open(Path("model_store/handbook_rules.json"), encoding="utf-8") as handle:
            data = json.load(handle)
        data["rulebook"]["version"] = "9.9.9"
        rb = Rulebook(data)
        with mock.patch("adjudication.advisory.load_advisory_model", side_effect=ModelUnavailable("no artifact")):
            result = recommend(
                AdvisoryInput(category="CD", severity="MINOR", recurrence=0, year_level=2),
                rulebook=rb,
            )
        self.assertFalse(result.available)
        self.assertIn("no artifact", result.reason)
