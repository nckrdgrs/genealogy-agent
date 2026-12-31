"""A test client that takes row numbers in addresses, which are easier to follow in a test than full IDs.

The app itself refuses them, as test_addresses.py shows.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi.testclient import TestClient as Plain

from genealogy_agent.db import PUBLIC_ID

PLACES = [(r"(/api/(?:person|case|questions|leads)/)(\d+)", "person"), (r"(/api/artifact/)(\d+)", "artifact"),
          (r"(/api/artifact/[^/]+/person/)(\d+)", "person"), (r"(/api/tree/)(\d+)", "tree"),
          (r"(/api/request/)(\d+)", "request"), (r"([?&]person_id=)(\d+)", "person"), (r"([?&]did=)(\d+)", "artifact"),
          (r"([?&]tree_id=)(\d+)", "tree"), (r"([?&]request_id=)(\d+)", "request")]


class TestClient(Plain):
    __test__ = False

    def request(self, method: str, url: Any, **kwargs: Any) -> Any:
        db = self.app.state.services.db  # type: ignore[attr-defined]
        for pattern, table in PLACES:
            url = re.sub(pattern + r"(?![\w-])", lambda m, t=table: m[1] + (
                db.value(f"SELECT {PUBLIC_ID[t]} FROM {t} WHERE id = ?", int(m[2])) or m[2]), str(url))
        return super().request(method, url, **kwargs)
