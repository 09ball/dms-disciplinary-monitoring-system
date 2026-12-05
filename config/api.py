import json

from django.http import JsonResponse


class ApiBadRequest(Exception):
    pass


def json_payload(request):
    if request.content_type == "application/json":
        try:
            data = json.loads((request.body or b"").decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError) as error:
            raise ApiBadRequest("The request body is not valid JSON.") from error
        if not isinstance(data, dict):
            raise ApiBadRequest("The request body must be a JSON object.")
        return data
    return request.POST


def int_field(data, name: str) -> int | None:
    value = data.get(name)
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def string_field(data, name: str) -> str:
    value = data.get(name)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiBadRequest(f"{name} must be a string.")
    return value.strip()


def list_field(data, request, name: str) -> list[str]:
    if data is request.POST:
        return request.POST.getlist(name)
    value = data.get(name, [])
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ApiBadRequest(f"{name} must be a list of strings.")
    return value


def json_error(message: str, status: int = 400) -> JsonResponse:
    return JsonResponse({"error": message}, status=status)
