"""Exercise network boundaries without requiring credentials or external services."""
from datetime import timedelta
from unittest import TestCase
from unittest.mock import patch
import httpx
from pydantic import ValidationError

from agent.evidence import now
from agent.models import factory
from agent.policy import Timeline
from agent.providers import Prometheus
from common.config import Settings


class Clients(TestCase):
    def config(self, **kwargs: str) -> Settings:
        from secrets import token_hex
        return Settings(internal_token=token_hex(24), **kwargs)

    def test_metrics_filter_and_peak(self) -> None:
        seen = []
        start = now() - timedelta(seconds=9)

        def reply(req: httpx.Request) -> httpx.Response:
            seen.append(req.url.params["query"])
            self.assertGreaterEqual(float(req.url.params["start"]), start.timestamp()+4)
            return httpx.Response(200, json={"data":{"result":[{"values":[
                [start.timestamp()+4, "NaN"], [start.timestamp()+5, "0.75"], [start.timestamp()+6,"0.1"]
            ]}]}})

        client = httpx.Client(transport=httpx.MockTransport(reply))
        with patch("agent.providers.settings", return_value=self.config()), \
                patch("agent.providers.httpx.Client", return_value=client):
            result = Prometheus().query(start)
        self.assertEqual(len(set(seen)), 6)
        self.assertTrue(all(r["data"]["value"] == .75 for r in result))

    def test_managed_metrics_missing(self) -> None:
        def reply(req: httpx.Request) -> httpx.Response:
            self.assertTrue(req.url.path.endswith("/projects/demo/location/global/prometheus/api/v1/query_range"))
            self.assertEqual(req.headers["Authorization"], "Bearer test")
            return httpx.Response(200, json={"data":{"result":[]}})

        client = httpx.Client(transport=httpx.MockTransport(reply))
        cfg = self.config(metrics_provider="gmp", gcp_project="demo")
        with patch("agent.providers.settings", return_value=cfg), \
                patch("agent.providers.access_token", return_value="test"), \
                patch("agent.providers.httpx.Client", return_value=client):
            result = Prometheus().query(now() - timedelta(seconds=90))
        self.assertEqual(len(result), 6)
        self.assertTrue(all(r["source"] == "unavailable" for r in result))

    def test_openai_schema(self) -> None:
        model = factory(self.config(llm_provider="openai", llm_model="test"))
        with patch("agent.models.httpx.post") as post:
            post.return_value.json.return_value = {"choices":[{"message":{"content":'{"events":["ok"]}'}}]}
            result = model.generate("order", {}, Timeline(events=[]))
            self.assertEqual(result.events, ["ok"])
            self.assertEqual(post.call_args.kwargs["json"]["response_format"]["type"], "json_schema")

    def test_vertex_invalid_json_fails_closed(self) -> None:
        model = factory(self.config(llm_provider="vertex", gcp_project="demo", llm_model="google/test"))
        with patch("agent.models.access_token", return_value="test"), patch("agent.models.httpx.post") as post:
            post.return_value.json.return_value = {"choices":[{"message":{"content":'{"unknown":1}'}}]}
            with self.assertRaises(ValidationError):
                model.generate("order", {}, Timeline(events=[]))
            self.assertIn("/endpoints/openapi/chat/completions", post.call_args.args[0])
