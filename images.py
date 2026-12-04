"""Images attached to user messages: validation, the per-request limit, and the wire format.

Inside the harness a message keeps `content` as plain text and carries its pictures in a
separate `images` list of data URLs, so the code that reads text (save commands, memory
recall, the decision gate, compaction, footers) never sees an image. `wire()` turns them
into OpenAI content parts only at the points where a request leaves for the model server.

Only inline `data:` URLs are accepted. A remote URL would make the model server fetch it,
so http(s) and every other scheme is refused.
"""
import base64
import binascii
import re

from fastapi import HTTPException

# Decoded size of one image. The chat UI shrinks pictures before sending; this bounds
# what any client can make the harness forward.
MAX_IMAGE_BYTES = 5 * 1024 * 1024
# Images in one message, before the profile's per-request limit is applied.
MAX_IMAGES_PER_MESSAGE = 4
DATA_URL = re.compile(r"data:(image/(?:png|jpeg|webp|gif));base64,([A-Za-z0-9+/=\s]+)", re.ASCII)
MAGIC = {"image/png": (b"\x89PNG\r\n\x1a\n",), "image/jpeg": (b"\xff\xd8\xff",),
         "image/gif": (b"GIF87a", b"GIF89a"), "image/webp": (b"RIFF",)}
# Shown to the model where an earlier picture used to be.
DROPPED_NOTE = "[An earlier image was attached here; it is no longer sent to the model.]"
SUMMARY_NOTE = "[The user attached {n} image(s) here.]"
REFUSED = "This profile or the loaded model does not accept images; send text, or attach the picture as a document"


def check_data_url(url):
    """Return url if it is an inline PNG, JPEG, WebP or GIF within the size limit, else raise ValueError."""
    if not isinstance(url, str):
        raise ValueError("Image URL must be a string")
    match = DATA_URL.fullmatch(url)
    if not match:
        raise ValueError("Images must be inline data URLs (PNG, JPEG, WebP or GIF); remote image URLs are not accepted")
    # Base64 is 4 characters per 3 bytes: refuse an oversized one before decoding it.
    if len(match.group(2)) > MAX_IMAGE_BYTES * 4 // 3 + 16:
        raise ValueError(f"Image is larger than {MAX_IMAGE_BYTES // 1048576} MB")
    try:
        data = base64.b64decode(match.group(2), validate=False)
    except (binascii.Error, ValueError):
        raise ValueError("Image data is not valid base64") from None
    kind = match.group(1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(f"Image is larger than {MAX_IMAGE_BYTES // 1048576} MB")
    if not data.startswith(MAGIC[kind]) or kind == "image/webp" and data[8:12] != b"WEBP":
        raise ValueError("Image data does not match its declared type")
    return url


def split_parts(parts):
    """Split OpenAI content parts into (text, image data URLs).

    Text parts are joined as before; image_url parts must be valid data URLs. Anything
    else (files, audio, input_image) is refused rather than dropped.
    """
    if not 1 <= len(parts) <= 512:
        raise ValueError("Content must have 1 to 512 parts")
    texts, images = [], []
    for part in parts:
        if not isinstance(part, dict):
            raise ValueError("Content parts must be objects")
        if part.get("type") == "text" and set(part) == {"type", "text"} and isinstance(part["text"], str):
            texts.append(part["text"])
        elif part.get("type") == "image_url" and set(part) == {"type", "image_url"}:
            spec = part["image_url"]
            if isinstance(spec, str):
                spec = {"url": spec}
            # "detail" is an OpenAI hint vLLM ignores; accept it so clients that send it work.
            if not isinstance(spec, dict) or "url" not in spec or set(spec) - {"url", "detail"}:
                raise ValueError("image_url parts need a url")
            images.append(check_data_url(spec["url"]))
        else:
            raise ValueError("Only text and image_url content parts are supported; extract file text in the client")
    if len(images) > MAX_IMAGES_PER_MESSAGE:
        raise ValueError(f"At most {MAX_IMAGES_PER_MESSAGE} images per message")
    return "".join(texts), images


def limit_images(history, max_images):
    """Keep only the newest max_images pictures in a request.

    A model server allows a fixed number of images per prompt (vLLM's
    --limit-mm-per-prompt), so older ones are replaced with a short note that says a
    picture was there. A request with images for a profile that takes none is refused.
    """
    total = sum(len(m.get("images") or ()) for m in history)
    if not total:
        return history
    if max_images <= 0:
        raise HTTPException(400, REFUSED)
    keep = max_images
    result = []
    for message in reversed(history):
        images = message.get("images")
        if images:
            kept = images[len(images) - min(keep, len(images)):] if keep else []
            dropped = len(images) - len(kept)
            keep -= len(kept)
            message = {**message, "content": (DROPPED_NOTE + "\n") * dropped + (message.get("content") or "")}
            if kept:
                message["images"] = list(kept)
            else:
                message.pop("images")
        result.append(message)
    return result[::-1]


def wire(messages):
    """Messages as the model server takes them: images become image_url parts before the text."""
    if not any(m.get("images") for m in messages):
        return messages
    out = []
    for message in messages:
        images = message.get("images")
        if not images:
            out.append({k: v for k, v in message.items() if k != "images"})
            continue
        parts = [{"type": "image_url", "image_url": {"url": url}} for url in images]
        if message.get("content"):
            parts.append({"type": "text", "text": message["content"]})
        out.append({**{k: v for k, v in message.items() if k != "images"}, "content": parts})
    return out


def without_images(messages):
    """Text-only copies for a summary call: each picture becomes a note saying one was attached."""
    return [{**{k: v for k, v in m.items() if k != "images"},
             "content": SUMMARY_NOTE.format(n=len(m["images"])) + "\n" + (m.get("content") or "")}
            if m.get("images") else m for m in messages]
