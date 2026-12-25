from pcst.events import events_from_text, parse_transcript


def test_openai_and_anthropic_formats():
    oa = {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": [{"type": "text", "text": "hi"}]}]}
    ev = parse_transcript(oa)
    assert [e.role for e in ev] == ["system", "user"] and ev[1].content == "hi"
    an = {
        "system": "sys",
        "messages": [
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": [{"type": "text", "text": "a"}, {"type": "tool_use", "name": "x", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "content": "out"}]},
        ],
    }
    ev = parse_transcript(an)
    assert [e.role for e in ev] == ["system", "user", "assistant", "tool"]


def test_plain_text_transcript():
    ev = events_from_text("User: hello\nthere\nAssistant: hi\nTool (shell): ok")
    assert [e.role for e in ev] == ["user", "assistant", "tool"]
    assert ev[0].content == "hello\nthere" and ev[2].name == "shell"
