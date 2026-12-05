import json


def read_trace(sanction) -> dict:
    try:
        value = json.loads(sanction.rule_trace or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    value.pop("confidence", None)
    model = value.get("model")
    if isinstance(model, dict):
        model_trace = model.get("trace")
        if isinstance(model_trace, dict):
            model_trace.pop("confidence", None)
    return value
