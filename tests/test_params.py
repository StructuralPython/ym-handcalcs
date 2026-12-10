"""The `_hc` block's schema: ymprint 0.19+ validates values against HcParams."""
import pymupdf
import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match
from ymprint import Ymprint
from ymprint.errors import BlockError

from ym_handcalcs import convert_hc_block
from ym_handcalcs.params import HcParams


@pytest.fixture
def app() -> Ymprint:
    # The block itself, with its schema (an older ymprint's own `_hc` wrapper hides it).
    app = Ymprint(name="hc-test", plugin_blocks=False)
    app.register_block("_hc", convert_hc_block, override=True)
    return app


def test_the_block_declares_its_schema():
    assert convert_hc_block.ym_schema is HcParams


@pytest.mark.parametrize("value", [
    "x = 1",
    {"source": "x = 1", "namespace": "beam", "headings": "flat", "fractions": "inline"},
    {"path": "calc", "theme_color": "#0B5F66", "base_size": 9.5},
])
def test_valid_values(value):
    HcParams.model_validate(value)


@pytest.mark.parametrize("value, message", [
    ({"source": "a", "path": "b"}, "give either 'source' or 'path', not both"),
    ({"namespace": "b"}, "give either 'source' or 'path'"),
    ({"source": "a", "headings": "big"}, "Input should be 'calc', 'document' or 'flat'"),
    ({"source": "a", "namespace": "1x"}, "must be a Python identifier"),
    ({"source": "a", "base_size": 0}, "greater than 0"),
    ({"source": "a", "langauge": "en"}, "Extra inputs are not permitted"),
])
def test_invalid_values_say_what_is_wrong(app, tmp_path, value, message):
    with pytest.raises(BlockError, match=message):
        app.render({"Calcs": [{"_hc": value}]}, tmp_path / "out.pdf")


def test_the_source_keeps_its_braces_and_the_path_takes_templates(app, tmp_path):
    calc = tmp_path / "calc_B1.py"
    calc.write_text("label = f'{{x}}'\nn = 2\n")
    document = {
        "_vars": {"beam": "B1", "folder": str(tmp_path)},
        "Calcs": [
            {"_hc": {"source": "s = f'{{y}}'\nk = 3\n"}},
            {"_hc": {"path": "{{folder}}/calc_{{beam}}.py"}},
        ],
    }
    app.render(document, tmp_path / "out.pdf")
    with pymupdf.open(tmp_path / "out.pdf") as pdf:
        text = " ".join("".join(page.get_text() for page in pdf).split())
    assert "k = 3" in text and "n = 2" in text


def test_the_document_schema_describes_hc(app):
    schema = app.json_schema()
    hc = schema["$defs"]["block_hc"]
    validator = Draft202012Validator(schema)
    assert not list(validator.iter_errors({"X": {"_hc": "x = 1"}}))
    errors = list(validator.iter_errors({"X": {"_hc": {"namespace": "b"}}}))
    assert best_match(iter(errors)).message == "'source' is a required property"
    assert "description" in hc
