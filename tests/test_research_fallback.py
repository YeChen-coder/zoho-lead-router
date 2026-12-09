"""When a model's free daily quota is used up, research moves to the next model."""
from types import SimpleNamespace

from lead_router.research import Researcher


class QuotaError(Exception):
    code = 429

    def __str__(self):
        return "429 RESOURCE_EXHAUSTED quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier"


class FakeModels:
    def __init__(self):
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append(model)
        if model == "primary":
            raise QuotaError()
        return SimpleNamespace(text='{"found": true, "company_name": "Acme", "confidence": "high", "source_ids": [1]}')


def test_daily_quota_switches_model_without_waiting():
    r = Researcher("k", "k", model="primary", fallback_models=["backup"])
    fake = FakeModels()
    r.gemini = SimpleNamespace(models=fake)
    out = r._extract("Acme", [{"title": "Acme", "url": "https://acme.example", "content": "Acme Inc."}], [])
    assert out.company_name == "Acme"
    assert fake.calls == ["primary", "backup"]
    # the used-up model is skipped on the next lookup
    r._extract("Acme", [{"title": "Acme", "url": "https://acme.example", "content": "Acme Inc."}], [])
    assert fake.calls == ["primary", "backup", "backup"]
