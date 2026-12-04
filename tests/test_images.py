"""Images on user messages: validation, the per-request limit, the wire format and saving."""
import base64
import json
from uuid import uuid4

import httpx
import pytest

import images
from test_app import setup, ask, HEADERS

PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 32).decode()
JPEG = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0" + b"\0" * 32).decode()
VISION = {"max_images": 2}


def picture(url=PNG, text="What is this?"):
    return {"role": "user", "content": [{"type": "image_url", "image_url": {"url": url}}, {"type": "text", "text": text}]}


def chat_bodies(calls):
    return [json.loads(c.content) for c in calls if c.url.path == "/v1/chat/completions"]


@pytest.mark.parametrize("url, reason", [
    ("https://example.com/cat.png", "remote"),
    ("http://10.0.0.5/cat.png", "remote"),
    ("file:///etc/passwd", "remote"),
    ("data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=", "remote"),
    ("data:image/png;base64," + base64.b64encode(b"\xff\xd8\xff\xe0jpeg").decode(), "declared type"),
    ("data:image/png;base64," + "A" * (images.MAX_IMAGE_BYTES * 4 // 3 + 40), "larger"),
])
def test_only_valid_inline_images_are_accepted(url, reason):
    with pytest.raises(ValueError, match=reason):
        images.check_data_url(url)


def test_valid_images_and_detail_hint_are_accepted():
    text, found = images.split_parts([{"type": "image_url", "image_url": {"url": PNG, "detail": "auto"}},
                                      {"type": "image_url", "image_url": JPEG}, {"type": "text", "text": "Hi"}])
    assert (text, found) == ("Hi", [PNG, JPEG])
    with pytest.raises(ValueError, match="At most"):
        images.split_parts([{"type": "image_url", "image_url": {"url": PNG}}] * (images.MAX_IMAGES_PER_MESSAGE + 1))


def test_limit_keeps_the_newest_images_and_notes_the_rest():
    history = [{"role": "user", "content": "one", "images": [PNG, JPEG]}, {"role": "assistant", "content": "ok"},
               {"role": "user", "content": "two", "images": [PNG]}]
    limited = images.limit_images(history, 2)
    assert limited[0] == {"role": "user", "content": images.DROPPED_NOTE + "\none", "images": [JPEG]}
    assert limited[2]["images"] == [PNG]
    assert history[0]["images"] == [PNG, JPEG], "the caller's history is not changed"
    assert "images" not in images.limit_images(history, 1)[0]
    assert images.limit_images([{"role": "user", "content": "x"}], 0) == [{"role": "user", "content": "x"}]


def test_wire_and_summary_forms():
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "look", "images": [PNG]}]
    assert images.wire(messages)[1] == {"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": PNG}}, {"type": "text", "text": "look"}]}
    assert images.wire(messages)[0] == messages[0]
    assert images.without_images(messages)[1] == {"role": "user", "content": "[The user attached 1 image(s) here.]\nlook"}


def test_profile_without_images_refuses_them_with_a_clear_error(tmp_path):
    client, calls = setup(tmp_path)
    with client:
        response = ask(client, messages=[picture()])
        assert response.status_code == 400 and "does not accept images" in response.text
        assert not chat_bodies(calls)


@pytest.mark.parametrize("message", [
    {"role": "user", "content": "hi", "images": [PNG]},
    {"role": "assistant", "content": [{"type": "image_url", "image_url": {"url": PNG}}]},
    {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}]},
])
def test_images_set_directly_on_assistant_turns_or_remote_are_rejected(tmp_path, message):
    client, calls = setup(tmp_path, VISION)
    with client:
        assert ask(client, messages=[message]).status_code == 400
        assert not chat_bodies(calls)


def test_images_reach_the_model_and_the_tokenizer_as_content_parts(tmp_path):
    client, calls = setup(tmp_path, VISION)
    with client:
        response = ask(client, messages=[picture(PNG, "first"), {"role": "assistant", "content": "A box"},
                                         picture(JPEG, "second"), {"role": "assistant", "content": "A cat"},
                                         picture(PNG, "third")])
        assert response.status_code == 200
    body = chat_bodies(calls)[-1]
    users = [m for m in body["messages"] if m["role"] == "user"]
    # max_images 2: the oldest picture becomes a note, the newest two are sent.
    assert users[0]["content"] == images.DROPPED_NOTE + "\nfirst"
    assert users[1]["content"][0] == {"type": "image_url", "image_url": {"url": JPEG}}
    assert users[2]["content"] == [{"type": "image_url", "image_url": {"url": PNG}}, {"type": "text", "text": "third"}]
    assert all("images" not in m for m in body["messages"])
    tokenize = [json.loads(c.content) for c in calls if c.url.path == "/tokenize"][-1]
    assert tokenize["messages"][-1]["content"][0]["type"] == "image_url"


def test_a_vision_preset_turns_images_on_only_for_its_model(tmp_path):
    preset = {"backend_model": "auto", "backend_presets": {"vision-model": {"max_images": 1}}}

    def served(name):
        def handler(request):
            if request.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": name, "max_model_len": 32768}]})
        return handler
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    client, _ = setup(tmp_path / "a", preset, handler=served("vision-model"))
    with client:
        assert client.get("/v1/profiles", headers=HEADERS).json()["data"][0]["max_images"] == 1
        assert ask(client, messages=[picture()]).status_code == 200
    client, _ = setup(tmp_path / "b", preset, handler=served("text-model"))
    with client:
        assert client.get("/v1/profiles", headers=HEADERS).json()["data"][0]["max_images"] == 0
        assert ask(client, messages=[picture()]).status_code == 400


def test_max_images_needs_exact_vllm_counting(tmp_path):
    with pytest.raises(Exception, match="max_images requires"):
        setup(tmp_path, {"max_images": 1, "token_count_mode": "utf8_estimate"})[0].__enter__()


def test_compaction_summaries_never_carry_image_data(tmp_path):
    from test_compaction import PROFILE, fake_backend, history
    seen = []
    old = history()
    old[0] = {"role": "user", "content": [{"type": "image_url", "image_url": {"url": PNG}}, {"type": "text", "text": old[0]["content"]}]}
    old[-1] = picture(JPEG, old[-1]["content"])
    client, calls = setup(tmp_path, {**PROFILE, **VISION}, handler=fake_backend(seen))
    with client:
        assert ask(client, messages=old).status_code == 200
    summaries = [json.loads(c.content) for c in calls if c.url.path == "/v1/chat/completions"
                 and "visible_history_segment" in json.loads(c.content)["messages"][-1]["content"]]
    assert summaries, "the old turns were summarized"
    assert all("base64" not in json.dumps(b) for b in summaries)
    assert seen[0]["content"].startswith("[The user attached 1 image(s) here.]")
    final = chat_bodies(calls)[-1]["messages"][-1]
    assert final["content"][0] == {"type": "image_url", "image_url": {"url": JPEG}}, "the latest picture still goes to the model"


def test_saved_chats_keep_valid_images_only(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_CHAT_DB", str(tmp_path / "history.sqlite3"))
    client, _ = setup(tmp_path)
    path = "/v1/conversations/" + str(uuid4())
    message = {"id": "m1", "role": "user", "content": "look", "images": [PNG]}
    with client:
        assert client.put(path, headers=HEADERS, json={"profile": "local", "title": "t", "revision": 0, "messages": [message]}).status_code == 200
        assert client.get(path, headers=HEADERS).json()["messages"][0]["images"] == [PNG]
        bad = {**message, "images": ["https://example.com/a.png"]}
        assert client.put(path, headers=HEADERS, json={"profile": "local", "title": "t", "revision": 1, "messages": [bad]}).status_code in {400, 422}


def test_images_reach_the_model_in_every_tool_loop_round(tmp_path):
    from test_research import research_setup, completion, tool
    rounds = []

    def backend(request):
        if request.url.path.endswith("chat/completions"):
            rounds.append(json.loads(request.content))
            if len(rounds) == 1:
                return completion({"role": "assistant", "content": None, "tool_calls": [tool()]}, "tool_calls")
            return completion()
    client, _ = research_setup(tmp_path, backend, **VISION)
    with client:
        assert ask(client, messages=[picture(PNG, "What backup policy does this screenshot show?")]).status_code == 200
    assert len(rounds) == 2
    for body in rounds:
        user = next(m for m in body["messages"] if m["role"] == "user")
        assert user["content"][0] == {"type": "image_url", "image_url": {"url": PNG}}
        assert all("images" not in m for m in body["messages"])
