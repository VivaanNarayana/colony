from colony.coordinates import coordinates
from scripts.token_evaluation.reader_profiles import telemetry


def test_coordinates():
    import json
    for code, expected, stride in [
        ('x.strip("~")[-2::-2]', ["a b", [1]], True),
        ('x.upper()[-3:]', ["~A B~", [2, 3, 4]], False),
        ('x.replace(" ", "")[9:]', ["~ab~", []], False),
        ('x[::-2]', ["~a b~", [4, 2, 0]], True),
    ]:
        out = coordinates("Explain f('~a b~')", "def f(x): return " + code)
        assert json.loads(out.text.splitlines()[1]) == [expected]
        assert out.stride == stride
    assert 'SS' in coordinates("f('\u00df')", "def f(x): return x.upper()[:1]").text


def test_no_execution():
    for expr in ("g(x)[:3]", "x.split()[0:2]", "x[::0]", "x[::g()]", "x.replace('a',g())[:]"):
        assert not coordinates("f('abc')", "def f(x): return " + expr).text
    assert not coordinates("f('a'); g('b')", "def f(x): return x[:2]").text


def test_cache_unknown(tmp_path):
    p = tmp_path / "schema"
    p.write_bytes(b"test")
    args = ['model_reasoning_effort="low"']
    assert telemetry(args, p, [])["reported_cached"] is None
    usage = dict(input_tokens=20, cached_input_tokens=0, reasoning_output_tokens=2)
    assert telemetry(args, p, [{"usage": usage}])["input_uncovered"] == 20


def test_join_collisions():
    code = 'def f(x): return "/".join(w[-1].lower() for w in x.split()) or "na"'
    assert "[5, 0]" in coordinates("f('a b /'); f('')", code).text
    assert not coordinates("f('a b /')", code.replace("split()", "split('x')")).text
