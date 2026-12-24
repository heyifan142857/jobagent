from app.llm import LlmRenderResult, render_result


class StubEngine:
    def render(self, system_message, human_message, fallback):
        return "stub output"

    def warnings(self):
        return ["stub-warning-1"]


def test_render_result_module_function_returns_llm_render_result():
    engine = StubEngine()
    rr = render_result(engine, "sys", "human", fallback=lambda: "fallback")
    assert isinstance(rr, LlmRenderResult)


def test_render_result_text_matches_engine_render():
    engine = StubEngine()
    rr = render_result(engine, "sys", "human", fallback=lambda: "fallback")
    assert rr.text == "stub output"


def test_render_result_warnings_match_engine_warnings():
    engine = StubEngine()
    rr = render_result(engine, "sys", "human", fallback=lambda: "fallback")
    assert rr.warnings == ["stub-warning-1"]


def test_render_result_is_frozen():
    rr = render_result(StubEngine(), "sys", "human", fallback=lambda: "fallback")
    try:
        rr.text = "modified"
        assert False, "should have raised"
    except Exception:
        pass


def test_render_result_with_empty_warnings():
    class QuietEngine:
        def render(self, system_message, human_message, fallback):
            return "quiet"
        def warnings(self):
            return []

    rr = render_result(QuietEngine(), "sys", "human", fallback=lambda: "fallback")
    assert rr.text == "quiet"
    assert rr.warnings == []
