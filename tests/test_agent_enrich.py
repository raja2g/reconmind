import json
from dataclasses import dataclass

from reconmind.agent.enrich import EnrichedLLM


@dataclass(frozen=True)
class Req:
    system: str
    user: str
    model: str = "m"
    prompt_version: str = "v1"
    max_output_tokens: int = 100


class Inner:
    mode = "mock"

    def __init__(self):
        self.seen = []

    def complete(self, request):
        self.seen.append(request)
        return "answer"


def test_extras_are_added_to_the_json_message():
    inner = Inner()
    client = EnrichedLLM(inner, {"policy_excerpts": ["x"]})
    assert client.complete(Req("s", json.dumps({"a": 1}))) == "answer"
    data = json.loads(inner.seen[0].user)
    assert data == {"a": 1, "policy_excerpts": ["x"]}
    assert inner.seen[0].system == "s" and inner.seen[0].model == "m"


def test_existing_keys_are_not_overwritten():
    inner = Inner()
    EnrichedLLM(inner, {"a": 99}).complete(Req("s", json.dumps({"a": 1})))
    assert json.loads(inner.seen[0].user)["a"] == 1


def test_non_json_message_passes_through_unchanged():
    inner = Inner()
    request = Req("s", "plain text")
    EnrichedLLM(inner, {"k": 1}).complete(request)
    assert inner.seen[0] is request


def test_no_extras_passes_the_same_request():
    inner = Inner()
    request = Req("s", "{}")
    EnrichedLLM(inner, {}).complete(request)
    assert inner.seen[0] is request


def test_non_dataclass_request_is_copied_not_mutated():
    class Plain:
        def __init__(self, user):
            self.user, self.system = user, "s"

    inner = Inner()
    original = Plain(json.dumps({"a": 1}))
    EnrichedLLM(inner, {"b": 2}).complete(original)
    assert json.loads(inner.seen[0].user) == {"a": 1, "b": 2}
    assert json.loads(original.user) == {"a": 1} and inner.seen[0].system == "s"


def test_mode_comes_from_the_inner_client():
    assert EnrichedLLM(Inner(), {}).mode == "mock"


def test_output_is_deterministic():
    inner = Inner()
    client = EnrichedLLM(inner, {"b": 2, "a": 1})
    client.complete(Req("s", json.dumps({"z": 0})))
    client.complete(Req("s", json.dumps({"z": 0})))
    assert inner.seen[0].user == inner.seen[1].user
