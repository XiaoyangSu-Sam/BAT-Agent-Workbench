"""Verify offline copies of the upstream files pinned in docs/bundled-skills.md."""

from hashlib import sha256
from pathlib import Path

import pytest


BUNDLED = Path(__file__).resolve().parents[1] / "bundled_skills"


@pytest.mark.parametrize(("path", "upstream_digest"), [
    ("code-review/SKILL.md", "ec5fc8855cb4648b4f2c79b608f8c8824a2da6a683330524c4d6283e4a3954c4"),
    ("code-review/LICENSE.txt", "96e78a9ce85795b117c8929887bdb78f88bf23f7b85a31f0872cde4dff7e92cd"),
    ("context-map/SKILL.md", "af0037b06a0b56a5014e16a32538ac419725638659428b7e229ed5bbb9087a37"),
    ("context-map/LICENSE.txt", "e32449d23085399adc1222f7a17408b730550258e51627c153cb108ca9955823"),
    ("frontend-design/SKILL.md", "d91970639e9f5c37682ac7ab60094d35f1c7c1f38d731bd56396563aee10c1d3"),
    ("frontend-design/LICENSE.txt", "0d542e0c8804e39aa7f37eb00da5a762149dc682d7829451287e11b938e94594"),
    ("systematic-debugging/LICENSE.txt", "a37e0e9697144819e1d965176ac4ae5bc3fa02d11e7812036bbcadf6dafe2400"),
])
def test_bundled_copy_matches_upstream(path, upstream_digest):
    assert sha256((BUNDLED / path).read_bytes()).hexdigest() == upstream_digest
