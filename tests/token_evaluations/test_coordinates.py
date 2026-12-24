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
        assert json.loads(out.text.splitlines()[1]) == [[expected[0], [[i, expected[0][i]] for i in expected[1]]]]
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


def test_character_check():
    src = 'def f(x): return x.strip(".")[-2::-2] or "unset"'
    info = coordinates("f('H2- Q_l'); f('...')", src)
    assert info.matches(["_ 2", "unset"])
    assert not info.matches(["l Q", "unset"])
    assert not info.matches(["_ 2", []])
    assert coordinates("f('x'); f(y)", src).matches([]) is None
    assert coordinates("f('\u00df')", "def f(x): return x.upper()[:2]").matches(["SS"])

def test_supplement_replay(monkeypatch):
    import hashlib

    import pytest

    from scripts.token_evaluation import initial_trace
    from scripts.token_evaluation import reader_profiles as rp
    monkeypatch.setattr(initial_trace, "_lookup_payload", lambda _: {"evidence": [{"text": "src"}]})
    monkeypatch.setattr(rp, "reader_profile", lambda *a, **k: ("low", "extra"))
    prompt = b"question\nextra\nlookup"
    args = [prompt, hashlib.sha256(prompt).hexdigest(), "question", {"suffix": "\nlookup"}, True, "v1", "src"]
    assert rp.replay_supplement(*args)["supplemental_data"] == "extra"
    for index, value in [(0, b"changed"), (1, "wrong"), (2, "absent"), (5, ""), (6, "stale")]:
        bad = args.copy()
        bad[index] = value
        with pytest.raises(ValueError):
            rp.replay_supplement(*bad)

def test_focused_coordinates():
    for expr, eligible in [
        ('x[::3]', True), ('x[::-2]', True), ('x[-4:]', True), ('x[-2::1]', True),
        ('x.upper()[1:4]', False), ('x[-3:-1]', False), ('x[::-1]', False),
        ('"/".join(w[0].upper() for w in x.split())', False), ('g(x)[::2]', False),
    ]:
        info = coordinates("f('abc')", "def f(x): return " + expr)
        assert bool(info.focused_text) is eligible
    assert coordinates("f('abc')", "def f(x): return x[1:3]").matches(["bc"])


def test_supplement_guards(monkeypatch):
    from scripts.token_evaluation import native, reader_profiles
    monkeypatch.setattr(reader_profiles, "reader_profile", lambda *a, **kw: ("low", "hint"))
    protocol = {"target": {"runtime_hashes": {"colony/coordinates.py": "hash"}}}
    task = {"question": "Explain f('abc')", "phase": "reuse"}
    supplement = native.verified_supplement
    assert supplement(protocol, task, {}, "current", False) == "hint"
    assert not supplement({"target": {}}, task, {}, "current", False)
    assert not supplement(protocol, task, {}, "combined", False)
    assert not supplement(protocol, task, {}, "current", True)
    assert not supplement(protocol, dict(task, phase="learn"), {}, "current", False)
    assert not supplement(protocol, dict(task, question="Refresh the file"), {}, "current", False)
