# Images

A profile can let the model see pictures attached to user messages: screenshots of an
error, a photo of a device label, a diagram. Images are off unless a profile turns them on,
and they work only when the model server loads a vision model with its vision encoder.

## Turning images on

1. Serve a vision model with its encoder loaded. For vLLM that means **not** passing
   `--language-model-only`, and capping images so their memory is predictable:

   ```text
   --limit-mm-per-prompt '{"image":2,"video":0}'
   --mm-processor-kwargs '{"max_pixels":2097152}'
   ```

   The encoder needs GPU memory of its own. A server started with a fixed
   `--kv-cache-memory` does not shrink the KV cache to make room: lower it yourself, or
   the first large image runs out of memory.

2. Set `max_images` in the profile's preset for that model, at or below the server's image
   limit:

   ```yaml
   backend_presets:
     qwen3.8-27b:
       max_images: 2
   ```

   Putting it in the preset, not on the profile itself, means another model loaded later
   (or the same profile in another deployment) does not inherit it. `max_images` on the
   profile applies to every model.

`max_images` requires `token_count_mode: vllm`, because vLLM's `/tokenize` counts image
tokens and the other modes cannot. Restart the harness after editing the profiles file.

`GET /v1/profiles` reports each profile's effective `max_images` for the loaded model; the
chat UI shows image attachment only where it is above 0.

## What the harness accepts

- OpenAI `image_url` content parts on **user** messages, as inline `data:` URLs (PNG,
  JPEG, WebP or GIF), up to 5 MB decoded and 4 per message. The decoded bytes must match
  the declared type.
- Remote URLs (http, https, file or any other scheme) are refused. The model server would
  fetch them itself, which would let a client make it reach any address.
- Images on system, assistant or tool messages are refused.
- A request with images to a profile whose effective `max_images` is 0 gets a 400 saying
  the profile or model does not accept images, before anything reaches the model.

The request byte limit (`max_request_bytes`) still applies to the whole request, images
included.

## How many images a request carries

A model server allows a fixed number of images per prompt. The harness keeps the newest
`max_images` pictures in the conversation and replaces each older one with a short note,
`[An earlier image was attached here; it is no longer sent to the model.]`, so the model
knows a picture was there. The chat UI does the same before sending, so a long chat does
not upload every picture on every turn.

Context compaction summarizes older turns as text: a picture in a summarized turn becomes
`[The user attached N image(s) here.]` in the summary input. Image data never goes to the
summary call.

## Inside the harness

`images.py` holds the rules. A validated message keeps `content` as plain text and carries
its pictures in a separate `images` list, so the code that reads text (save commands,
memory recall, the decision gate, compaction, the number check) never sees image data.
`wire()` turns the list into content parts only where a request leaves for the model
server: the chat call, the tool loop and `/tokenize`.

## Chat UI

The paperclip button takes images alongside documents when the profile allows them, and a
screenshot can be pasted or dropped into the message box. Each picture is shrunk in the
browser to at most about 2 megapixels and 2,048 pixels on its long edge, then encoded as
WebP (JPEG where the browser can't write WebP). The shrunk copy is what is sent and what is
saved with the chat; the original file is never uploaded. Thumbnails show above the box
before sending and in the conversation afterwards; click one to enlarge it.
