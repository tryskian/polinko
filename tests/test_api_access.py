import base64
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from polinko.api.app_factory import create_app
from polinko.config import load_config


class ApiAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        with patch.dict(
            os.environ, {"OPENAI_API_KEY": "sk-test-key-123456789012345"}, clear=True
        ):
            config = load_config(dotenv_path="__missing__.env")
        self.config = replace(
            config,
            session_db_path=str(self.root / "memory.db"),
            history_db_path=str(self.root / "history.db"),
            vector_db_path=str(self.root / "vector.db"),
            vector_enabled=False,
            log_level="ERROR",
        )

    def client(self, config=None, host="127.0.0.1", peer="127.0.0.1", headers=None):
        client = TestClient(
            create_app(config or self.config),
            base_url=f"http://{host}",
            client=(peer, 50000),
            headers=headers,
        )
        self.addCleanup(client.close)
        return client

    def test_default_preserves_local_workflow_and_denies_remote_peer(self):
        local = self.client()
        self.assertEqual(
            local.post("/chats", json={"session_id": "fixture"}).status_code, 200
        )
        self.assertEqual(local.get("/chats").status_code, 200)
        self.assertEqual(self.client(peer="192.0.2.10").get("/chats").status_code, 403)
        self.assertEqual(
            local.get("/chats", headers={"Host": "untrusted.example"}).status_code, 403
        )
        self.assertEqual(
            local.get(
                "/chats", headers={"Origin": "https://untrusted.example"}
            ).status_code,
            403,
        )
        self.assertEqual(
            local.get("/chats", headers={"Origin": "null"}).status_code, 403
        )
        self.assertEqual(
            local.get("/chats", headers={"Origin": "http://127.0.0.1"}).status_code, 200
        )

    def test_remote_mode_requires_explicit_host_and_token(self):
        key = "test-api-key-" + "a" * 40
        config = replace(
            self.config, server_api_key=key, allowed_hosts=("research.example",)
        )
        remote = self.client(config, host="research.example", peer="192.0.2.10")
        self.assertEqual(remote.get("/health").status_code, 200)
        self.assertEqual(remote.get("/chats").status_code, 401)
        self.assertEqual(
            remote.get("/chats", headers={"Authorization": "Bearer wrong"}).status_code,
            401,
        )
        self.assertEqual(
            remote.get(
                "/chats", headers={"Authorization": f"Bearer {key}"}
            ).status_code,
            200,
        )
        self.assertEqual(
            remote.get(
                "/chats",
                headers={"Authorization": f"Bearer {key}", "Host": "untrusted.example"},
            ).status_code,
            403,
        )

    def test_image_access_requires_containment_after_symlink_resolution(self):
        approved = self.root / "approved"
        approved.mkdir()
        payload = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lNsAAAAASUVORK5CYII="
        )
        inside = approved / "inside.png"
        outside = self.root / "outside.png"
        inside.write_bytes(payload)
        outside.write_bytes(payload)
        link = approved / "escaped.png"
        link.symlink_to(outside)
        client = self.client(replace(self.config, viz_image_roots=(str(approved),)))
        allowed = client.get("/viz/pass-fail/image", params={"path": str(inside)})
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.content, payload)
        for target in [outside, link, approved / ".." / "outside.png"]:
            self.assertEqual(
                client.get(
                    "/viz/pass-fail/image", params={"path": str(target)}
                ).status_code,
                403,
            )

    def test_remote_config_rejects_weak_keys_and_wildcard_hosts(self):
        for extra in [
            {"POLINKO_SERVER_API_KEY": "short"},
            {"POLINKO_SERVER_API_KEY": ""},
            {"POLINKO_ALLOWED_HOSTS": "*"},
        ]:
            with patch.dict(
                os.environ,
                {"OPENAI_API_KEY": "sk-test-key-123456789012345", **extra},
                clear=True,
            ):
                with self.assertRaises(RuntimeError):
                    load_config(dotenv_path="__missing__.env")
