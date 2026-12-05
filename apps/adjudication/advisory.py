import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from django.conf import settings

from students.models import YEAR_LEVELS

from . import policy
from .rulebook import RECURRENCE_DOMAIN_MAX, Rulebook, get_rulebook

FEATURE_FIELDS = ("category", "severity", "recurrence", "year_level")
MODEL_FORMAT_VERSION = 1
DEFAULT_MODEL_FILENAME = "decision_tree.joblib"
UNAVAILABLE_MODEL_VERSION = "unavailable"


class ModelUnavailable(Exception):
    pass


class AdvisoryError(Exception):
    pass


@dataclass(frozen=True)
class AdvisoryInput:
    category: str
    severity: str
    recurrence: int
    year_level: int


@dataclass(frozen=True)
class LoadedAdvisory:
    model: Any
    metadata: dict


@dataclass(frozen=True)
class Recommendation:
    available: bool
    reason: str | None
    advisory_input: dict
    model_version: str
    model_rulebook_version: str | None
    predicted_sanction: str | None
    recommended_sanction: str | None
    baseline_sanction: str | None
    baseline_rule_id: str | None
    baseline_section: str | None
    baseline_parameters: dict
    conflict: bool
    actionability: dict
    permitted_outcomes: list[dict]
    departure_policy: dict
    model_trace: dict | None
    in_validated_domain: bool

    def to_trace(self) -> dict:
        return {
            "type": "decision_tree_advisory",
            "format_version": MODEL_FORMAT_VERSION,
            "available": self.available,
            "reason": self.reason,
            "input": self.advisory_input,
            "validated_domain": {
                "recurrence": [0, RECURRENCE_DOMAIN_MAX],
                "year_levels": list(YEAR_LEVELS),
                "in_domain": self.in_validated_domain,
            },
            "model": {
                "version": self.model_version,
                "rulebook_version": self.model_rulebook_version,
                "trace": self.model_trace,
            },
            "recommendation": {
                "predicted_sanction": self.predicted_sanction,
                "recommended_sanction": self.recommended_sanction,
                "conflict_with_baseline": self.conflict,
                "actionability": self.actionability,
            },
            "rulebook": {
                "baseline_sanction": self.baseline_sanction,
                "baseline_rule_id": self.baseline_rule_id,
                "baseline_section": self.baseline_section,
                "baseline_parameters": self.baseline_parameters,
                "permitted_outcomes": self.permitted_outcomes,
                "departure_policy": self.departure_policy,
            },
        }


def _canonical_digest(rows: list[dict], *, rulebook_version: str, max_depth: int, seed: int) -> str:
    payload = {
        "rows": rows,
        "rulebook_version": rulebook_version,
        "features": list(FEATURE_FIELDS),
        "max_depth": max_depth,
        "seed": seed,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def training_rows(rulebook: Rulebook | None = None) -> list[dict]:
    rulebook = rulebook or get_rulebook()
    rows: list[dict] = []
    cells = sorted({(offense.category, offense.severity) for offense in rulebook.offenses})
    for category, severity in cells:
        for recurrence in range(RECURRENCE_DOMAIN_MAX + 1):
            for year_level in YEAR_LEVELS:
                matches = rulebook.matching_rules(category, severity, recurrence, year_level)
                if len(matches) != 1:
                    raise AdvisoryError(
                        f"The rulebook matched {len(matches)} rules for {category}/{severity}, "
                        f"recurrence {recurrence}, year {year_level}."
                    )
                rule = matches[0]
                rows.append(
                    {
                        "category": category,
                        "severity": severity,
                        "recurrence": recurrence,
                        "year_level": year_level,
                        "sanction_class": rule.sanction_class,
                        "rule_id": rule.rule_id,
                    }
                )
    return rows


def _feature_row(row: dict) -> dict:
    return {field: row[field] for field in FEATURE_FIELDS}


def _build_pipeline(*, max_depth: int, seed: int):
    from sklearn.pipeline import Pipeline
    from sklearn.tree import DecisionTreeClassifier
    from sklearn.feature_extraction import DictVectorizer

    return Pipeline(
        [
            ("vectorizer", DictVectorizer(sparse=False)),
            (
                "tree",
                DecisionTreeClassifier(
                    criterion="entropy",
                    max_depth=max_depth,
                    min_samples_leaf=1,
                    random_state=seed,
                ),
            ),
        ]
    )


def train_advisory_model(
    output_path: Path | str | None = None,
    *,
    rulebook: Rulebook | None = None,
    max_depth: int = 12,
    seed: int = 0,
) -> dict:
    rulebook = rulebook or get_rulebook()
    rows = training_rows(rulebook)
    features = [_feature_row(row) for row in rows]
    targets = [row["sanction_class"] for row in rows]

    pipeline = _build_pipeline(max_depth=max_depth, seed=seed)
    pipeline.fit(features, targets)
    predictions = list(pipeline.predict(features))
    agreement = sum(pred == truth for pred, truth in zip(predictions, targets)) / len(targets)

    import sklearn

    digest = _canonical_digest(rows, rulebook_version=rulebook.version, max_depth=max_depth, seed=seed)
    metadata = {
        "format_version": MODEL_FORMAT_VERSION,
        "model_version": f"pocdt-{rulebook.version}-{digest[:12]}",
        "rulebook_id": rulebook.rulebook_id,
        "rulebook_version": rulebook.version,
        "feature_fields": list(FEATURE_FIELDS),
        "feature_names": list(pipeline.named_steps["vectorizer"].get_feature_names_out()),
        "training_profile_count": len(rows),
        "training_agreement": round(agreement, 6),
        "training_data_sha256": digest,
        "hyperparameters": {"max_depth": max_depth, "seed": seed, "criterion": "entropy"},
        "sklearn_version": sklearn.__version__,
    }
    artifact = {"model": pipeline, "metadata": metadata}

    path = Path(output_path) if output_path else Path(settings.ADVISORY_MODEL_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(handle)
    try:
        import joblib

        joblib.dump(artifact, temporary)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return metadata


@lru_cache(maxsize=8)
def _load_cached(path: str, modified_ns: int, size: int) -> LoadedAdvisory:
    try:
        import joblib

        artifact = joblib.load(path)
    except Exception as error:
        raise ModelUnavailable(f"The model artifact could not be read: {error}") from error

    if not isinstance(artifact, dict):
        raise ModelUnavailable("The model artifact is not a recognised format.")
    model = artifact.get("model")
    metadata = artifact.get("metadata")
    if model is None or not hasattr(model, "predict"):
        raise ModelUnavailable("The model artifact contains no usable estimator.")
    if not isinstance(metadata, dict):
        raise ModelUnavailable("The model artifact has no metadata.")
    for field in ("format_version", "model_version", "rulebook_version", "feature_fields"):
        if field not in metadata:
            raise ModelUnavailable(f"The model metadata is missing {field!r}.")
    if metadata["format_version"] != MODEL_FORMAT_VERSION:
        raise ModelUnavailable(
            f"The model format {metadata['format_version']!r} is not supported (expected {MODEL_FORMAT_VERSION})."
        )
    if tuple(metadata["feature_fields"]) != FEATURE_FIELDS:
        raise ModelUnavailable("The model was trained on different inputs than this application supplies.")
    return LoadedAdvisory(model=model, metadata=metadata)


def load_advisory_model(path: Path | str | None = None) -> LoadedAdvisory:
    path = Path(path) if path else Path(settings.ADVISORY_MODEL_PATH)
    try:
        stat = path.stat()
    except OSError as error:
        raise ModelUnavailable(
            f"No model artifact is available at {path}; retrain with 'python manage.py train_advisory_model'."
        ) from error
    if not path.is_file():
        raise ModelUnavailable(f"The model path {path} is not a file.")
    return _load_cached(str(path.resolve()), stat.st_mtime_ns, stat.st_size)


def clear_model_cache() -> None:
    _load_cached.cache_clear()


def _json_value(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "item"):
        return value.item()
    return str(value)


def _predict_with_trace(loaded: LoadedAdvisory, features: dict) -> tuple[str, list[dict]]:
    pipeline = loaded.model
    try:
        vectorizer = pipeline.named_steps["vectorizer"]
        tree = pipeline.named_steps["tree"]
    except AttributeError as error:
        raise ModelUnavailable("The model artifact is not the expected vectorizer/tree pipeline.") from error

    encoded = vectorizer.transform([features])
    row = encoded[0]
    prediction = str(pipeline.predict([features])[0])
    node = 0
    path: list[dict] = []
    feature_names = list(vectorizer.get_feature_names_out())
    while tree.tree_.children_left[node] != -1:
        feature_index = int(tree.tree_.feature[node])
        threshold = float(tree.tree_.threshold[node])
        value = float(row[feature_index])
        goes_left = value <= threshold
        path.append(
            {
                "feature": feature_names[feature_index],
                "value": _json_value(value),
                "threshold": _json_value(threshold),
                "direction": "<=" if goes_left else ">",
            }
        )
        node = int(tree.tree_.children_left[node] if goes_left else tree.tree_.children_right[node])

    classes = [str(item) for item in getattr(tree, "classes_", [])]
    if prediction not in classes:
        raise ModelUnavailable("The model returned an unknown class.")
    return prediction, path


def recommend(
    advisory_input: AdvisoryInput,
    *,
    rulebook: Rulebook | None = None,
    model_path: Path | str | None = None,
) -> Recommendation:
    rulebook = rulebook or get_rulebook()
    input_dict = {
        "category": advisory_input.category,
        "severity": advisory_input.severity,
        "recurrence": advisory_input.recurrence,
        "year_level": advisory_input.year_level,
    }
    baseline = policy.baseline_outcome(
        rulebook,
        category=advisory_input.category,
        severity=advisory_input.severity,
        recurrence=advisory_input.recurrence,
        year_level=advisory_input.year_level,
    )
    if baseline is None:
        raise AdvisoryError(
            "The rulebook has no unique baseline for this profile, so no recommendation can be made."
        )

    in_domain = (
        advisory_input.category in rulebook.category_codes
        and advisory_input.severity in rulebook.severity_codes
        and 0 <= advisory_input.recurrence <= RECURRENCE_DOMAIN_MAX
        and advisory_input.year_level in YEAR_LEVELS
    )
    reason: str | None = None
    predicted: str | None = None
    model_version = UNAVAILABLE_MODEL_VERSION
    model_rulebook_version: str | None = None
    model_trace: dict | None = None

    try:
        loaded = load_advisory_model(model_path)
    except ModelUnavailable as error:
        reason = str(error)
    else:
        model_rulebook_version = str(loaded.metadata["rulebook_version"])
        model_rulebook_id = loaded.metadata.get("rulebook_id")
        if model_rulebook_version != rulebook.version or (
            model_rulebook_id is not None and model_rulebook_id != rulebook.rulebook_id
        ):
            reason = (
                f"The model was trained for rulebook {model_rulebook_id or '?'} {model_rulebook_version} "
                f"but the current rulebook is {rulebook.rulebook_id} {rulebook.version}; retrain the model."
            )
        elif not in_domain:
            reason = (
                f"Recurrence {advisory_input.recurrence} or year level {advisory_input.year_level} is outside "
                f"the model's validated domain (recurrence 0-{RECURRENCE_DOMAIN_MAX}, year levels "
                f"{min(YEAR_LEVELS)}-{max(YEAR_LEVELS)}); the rulebook baseline still applies."
            )
        else:
            try:
                predicted, decision_path = _predict_with_trace(
                    loaded, _feature_row(input_dict)
                )
            except Exception as error:
                reason = f"The model could not produce a recommendation: {error}"
            else:
                model_version = str(loaded.metadata["model_version"])
                model_trace = {
                    "model_version": model_version,
                    "rulebook_version": model_rulebook_version,
                    "prediction": predicted,
                    "decision_path": decision_path,
                    "feature_importances": [
                        _json_value(value)
                        for value in getattr(loaded.model.named_steps["tree"], "feature_importances_", [])
                    ],
                }

    recommended = predicted if predicted is not None else baseline.sanction_class
    actionability = policy.recommendation_actionability(
        severity=advisory_input.severity,
        baseline_class=baseline.sanction_class,
        model_class=predicted,
        rulebook=rulebook,
    )
    return Recommendation(
        available=predicted is not None,
        reason=reason,
        advisory_input=input_dict,
        model_version=model_version,
        model_rulebook_version=model_rulebook_version,
        predicted_sanction=predicted,
        recommended_sanction=recommended,
        baseline_sanction=baseline.sanction_class,
        baseline_rule_id=baseline.rule_id,
        baseline_section=baseline.section,
        baseline_parameters={
            "parameter_id": baseline.parameter_id,
            "required_hours": baseline.required_hours,
            "suspension_days": baseline.suspension_days,
        },
        conflict=predicted is not None and predicted != baseline.sanction_class,
        actionability=actionability,
        permitted_outcomes=policy.permitted_class_options(
            severity=advisory_input.severity,
            baseline_class=baseline.sanction_class,
            rulebook=rulebook,
        ),
        departure_policy=rulebook.departure_policy,
        model_trace=model_trace,
        in_validated_domain=in_domain,
    )


def artifact_metadata(path: Path | str | None = None) -> dict:
    return load_advisory_model(path).metadata
