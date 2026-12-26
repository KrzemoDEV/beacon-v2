"""The files that belong with one a task names: its tests and its users
(specs/related.py). Pure: no model, no GitHub, no database."""

import pytest

from beacon.specs.related import find_tests, find_usages, subject_of


@pytest.mark.parametrize(
    ("source", "test"),
    [
        ("src/shop/pricing.py", "tests/test_pricing.py"),
        ("src/shop/pricing.py", "src/shop/pricing_test.py"),
        ("src/shop/pricing.py", "tests/unit/shop/test_pricing.py"),
        ("src/shop/pricing.py", "tests/test_shop_pricing.py"),
        ("src/shop/__init__.py", "tests/test_shop.py"),
        ("web/src/lib/pricing.ts", "web/src/lib/pricing.test.ts"),
        ("web/src/lib/pricing.ts", "web/tests/pricing.spec.ts"),
        ("web/src/Price.tsx", "web/src/Price.test.tsx"),
        ("web/src/lib/pricing.js", "web/src/lib/__tests__/pricing.js"),
        ("web/src/Price/index.tsx", "web/src/Price/Price.test.tsx"),
        ("pkg/pricing/total.go", "pkg/pricing/total_test.go"),
        ("src/main/java/shop/Pricing.java", "src/test/java/shop/PricingTest.java"),
        ("src/main/kotlin/shop/pricing.kt", "src/test/kotlin/shop/PricingTest.kt"),
        ("lib/shop/pricing.rb", "spec/shop/pricing_spec.rb"),
    ],
)
def test_a_test_file_is_found_by_the_naming_of_its_language(source: str, test: str) -> None:
    code = {source: "content\n", test: "the test\n", "docs/pricing.md": "notes\n"}

    assert find_tests(subject_of(source), code) == [test]


@pytest.mark.parametrize(
    ("source", "other"),
    [
        ("src/shop/pricing.py", "tests/test_pricing_rules.py"),
        ("src/shop/pricing.py", "tests/test_repricing.py"),
        ("web/src/lib/price.ts", "web/src/lib/pricing.test.ts"),
        ("pkg/pricing/total.go", "pkg/pricing/subtotal_test.go"),
        ("src/shop/pricing.py", "web/src/pricing.test.ts"),
    ],
)
def test_a_test_of_another_file_is_not_taken_for_this_one(source: str, other: str) -> None:
    assert find_tests(subject_of(source), {source: "content\n", other: "the test\n"}) == []


def test_the_test_that_imports_the_file_comes_before_its_namesake() -> None:
    code = {
        "src/shop/client.py": "",
        "tests/a/test_client.py": "from billing import client\n",
        "tests/b/test_client.py": "from shop import client\n",
    }

    found = find_tests(subject_of("src/shop/client.py"), code)

    assert found == ["tests/b/test_client.py", "tests/a/test_client.py"]


def test_nothing_is_looked_for_around_a_test_file() -> None:
    code = {
        "tests/test_pricing.py": "",
        "tests/test_test_pricing.py": "from tests import test_pricing\n",
    }
    subject = subject_of("tests/test_pricing.py")

    assert (find_tests(subject, code), find_usages(subject, code, ())) == ([], [])


def test_the_files_that_use_it_most_come_first_and_known_ones_are_left_out() -> None:
    code = {
        "src/shop/pricing.py": "",
        "src/app/once.py": "from shop import pricing\n",
        "src/app/twice.py": "import shop.pricing\n\nx = shop.pricing.TAX\n",
        "src/app/known.py": "from shop import pricing\n",
        "docs/notes.md": "shop.pricing\n",
    }

    found = find_usages(subject_of("src/shop/pricing.py"), code, {"src/app/known.py"})

    assert found == ["src/app/twice.py", "src/app/once.py"]


@pytest.mark.parametrize(
    ("path", "other", "text", "found"),
    [
        ("src/shop/client.py", "src/shop/sync.py", "from .client import Config", True),
        ("src/shop/client.py", "src/shop/sync.py", "from . import client", True),
        ("src/shop/client.py", "src/shop/sync.py", "import client", True),
        # Another package's own client.py.
        ("src/shop/client.py", "src/billing/api.py", "from .client import Config", False),
        ("src/shop/client.py", "src/billing/api.py", "from . import client", False),
        ("src/shop/client.py", "src/billing/api.py", "import client", False),
        ("src/shop/client.py", "src/billing/api.py", "from ..shop.client import Config", True),
        ("src/shop/client.py", "src/billing/api.py", "from ..shop import (\n    client,\n)", True),
        ("src/shop/client.py", "src/billing/api.py", "from shop import sync, client as c", True),
        ("src/shop/client.py", "src/billing/api.py", "import os, shop.client as c", True),
        ("src/shop/client.py", "src/billing/api.py", "from shop import sync", False),
        ("src/shop/client.py", "src/billing/api.py", "from other import client", False),
        ("src/shop/client.py", "tests/test_api.py", 'patch("shop.client.transport", fake)', True),
        ("src/shop/client.py", "src/billing/api.py", "x = workshop.client", False),
        # The standard library's module, not this one.
        ("src/shop/logging.py", "src/shop/api/views.py", "import logging", False),
        ("src/shop/__init__.py", "src/billing/api.py", "from shop import Config", True),
        ("tool.py", "scripts/run.py", "import tool", True),
        ("src/tool.py", "scripts/run.py", "from tool import main", True),
        ("web/src/lib/api.ts", "web/src/views/Home.tsx", 'import { get } from "../lib/api";', True),
        ("web/src/lib/api.ts", "web/src/views/Home.tsx", 'export * from "../lib/api.js";', True),
        (
            "web/src/lib/api.ts",
            "web/src/views/Home.tsx",
            'const a = await import("@/lib/api");',
            True,
        ),
        ("web/src/lib/api.ts", "web/src/views/Home.tsx", "const a = require('../lib/api');", True),
        ("web/src/lib/api.ts", "web/src/views/Home.tsx", 'import "src/lib/api";', True),
        # The view's own sibling, a package, another directory's api.ts.
        ("web/src/lib/api.ts", "web/src/views/Home.tsx", 'import { get } from "./api";', False),
        (
            "web/src/lib/api.ts",
            "web/src/views/Home.tsx",
            'import api from "some-package/api";',
            False,
        ),
        ("web/src/lib/api.ts", "web/src/views/Home.tsx", 'import api from "api";', False),
        (
            "web/src/lib/api.ts",
            "web/src/views/Home.tsx",
            'import { get } from "../admin/api";',
            False,
        ),
        ("web/src/lib/index.ts", "web/src/views/Home.tsx", 'import { get } from "../lib";', True),
        (
            "web/src/lib/index.ts",
            "web/src/views/Home.tsx",
            'import { get } from "@/lib/index";',
            True,
        ),
    ],
)
def test_an_import_counts_only_when_it_names_this_module(
    path: str, other: str, text: str, found: bool
) -> None:
    found_in = find_usages(subject_of(path), {path: "", other: f"{text}\n"}, ())

    assert found_in == ([other] if found else [])


@pytest.mark.parametrize(
    ("path", "other", "text"),
    [
        ("src/shop/pricing.py", "src/shop/evil.py", "from" + " " * 300_000 + "pricing"),
        ("src/shop/pricing.py", "src/shop/evil.py", "from " + "." * 300_000 + " pricing"),
        ("src/shop/pricing.py", "src/shop/evil.py", "from a" + ".a" * 150_000 + " pricing"),
        ("src/shop/pricing.py", "src/shop/evil.py", "from shop import (" + "pricing_, " * 60_000),
        ("src/shop/pricing.py", "src/shop/evil.py", "a." * 150_000 + "shop.pricing"),
        ("web/lib/pricing.ts", "web/a/Evil.tsx", "from" + " " * 300_000 + '"../lib/pricing"'),
    ],
    ids=["spaces", "dots", "dotted", "open-list", "prefix", "js-spaces"],
)
def test_text_built_to_stall_the_search_is_read_in_no_time(
    path: str, other: str, text: str
) -> None:
    # A pattern that backtracks would take minutes (the suite's timeout fails it).
    assert find_usages(subject_of(path), {path: "", other: text}, ()) == []
