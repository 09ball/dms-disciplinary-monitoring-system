from django.conf import settings
from django.http import HttpResponse, JsonResponse


class RequestBodyLimitMiddleware:

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            declared = int(request.META.get("CONTENT_LENGTH") or 0)
        except ValueError:
            return HttpResponse("Malformed Content-Length header.", status=400, content_type="text/plain")
        if declared > settings.MAX_REQUEST_BODY_BYTES:
            if request.path.startswith("/api/"):
                return JsonResponse({"error": "The upload is too large."}, status=413)
            return HttpResponse("The upload is too large.", status=413, content_type="text/plain")
        return self.get_response(request)
