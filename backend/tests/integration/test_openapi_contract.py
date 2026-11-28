"""docs/openapi.yaml must list exactly the implemented /api/v1 routes and methods (master guide §7.3)."""

import re

import jsonschema
import pytest
from django.urls import URLPattern, URLResolver, get_resolver

from tests.openapi_spec import SPEC, schema

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def implemented_routes(patterns=None, prefix=""):
    for pattern in patterns if patterns is not None else get_resolver().url_patterns:
        route = prefix + str(pattern.pattern)
        if isinstance(pattern, URLResolver):
            yield from implemented_routes(pattern.url_patterns, route)
        elif isinstance(pattern, URLPattern) and route.startswith("api/v1/"):
            path = "/" + re.sub(r"<(?:\w+:)?(\w+)>", r"{\1}", route.removeprefix("api/v1/"))
            view = getattr(pattern.callback, "view_class", None)
            methods = {m for m in HTTP_METHODS if view and hasattr(view, m)} or {"get"}
            yield path, methods


def test_every_implemented_route_is_documented_and_vice_versa():
    implemented = dict(implemented_routes())
    documented = {path: {m for m in item if m in HTTP_METHODS} for path, item in SPEC["paths"].items()}

    assert implemented == documented


def test_spec_documents_the_t05_workflow_routes():
    for path in (
        "/cases/{case_id}/evidence",
        "/proposals/{proposal_id}/decision",
        "/actions/{hold_id}/acknowledgements",
        "/cases/{case_id}/close",
    ):
        assert "post" in SPEC["paths"][path]


@pytest.mark.django_db
def test_error_responses_match_the_error_schema(api_client):
    response = api_client.get("/api/v1/cases")

    jsonschema.validate(response.json(), schema("Error"))


@pytest.mark.django_db
def test_me_matches_schema(api_client, owner_a):
    from tests.conftest import signed_in

    signed_in(api_client, owner_a[0])
    jsonschema.validate(api_client.get("/api/v1/auth/me").json(), schema("Me"))
