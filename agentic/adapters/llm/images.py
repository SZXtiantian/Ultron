"""Resolve explicit SDK photo references only when preparing a provider request."""
import base64
import json
from pathlib import Path

from agentic.sdk.contracts import identifier
from agentic.sdk.errors import AgenticError


MAX_PHOTO_BYTES = 4 * 1024 * 1024
MAX_ATTACHED_BYTES = 16 * 1024 * 1024


def image_mime(data):
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return 'image/webp'
    raise ValueError('Unsupported image format')


def photo_bytes(root, artifact_id, limit):
    if not identifier(artifact_id):
        raise AgenticError('image_artifact', 'Invalid photo artifact ID')
    store = (root / 'var/data/photos').resolve()
    directory = store / artifact_id
    try:
        metadata = directory / 'metadata.json'
        if directory.resolve() != directory or metadata.resolve() != metadata or not metadata.is_file():
            raise ValueError()
        with metadata.open('rb') as stream:
            header = stream.read(64 * 1024 + 1)
        if len(header) > 64 * 1024:
            raise ValueError()
        record = json.loads(header)
        if record['artifact_id'] != artifact_id or record['image_available'] is not True:
            raise ValueError()
        image = Path(record['image_path']).resolve(strict=True)
        if image.parent != directory or not image.is_file():
            raise ValueError()
        with image.open('rb') as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise AgenticError('image_size', 'Photo attachments exceed the request or single-image size limit')
        return image_mime(data), data
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        raise AgenticError('image_artifact', 'Expected an available image in the photo store') from None


def provider_messages(root, messages):
    remaining = MAX_ATTACHED_BYTES
    result = []
    for message in messages:
        if isinstance(message['content'], str):
            result.append(message)
            continue
        parts = []
        for part in message['content']:
            if part['type'] == 'image_artifact':
                mime, data = photo_bytes(root, part['artifact_id'], min(MAX_PHOTO_BYTES, remaining))
                remaining -= len(data)
                url = f'data:{mime};base64,' + base64.b64encode(data).decode('ascii')
                part = {'type':'image_url', 'image_url':{'url':url}}
            elif part['type'] == 'image_url' and part['image_url']['url'].startswith('data:'):
                try:
                    data = base64.b64decode(part['image_url']['url'].split(',', 1)[1], validate=True)
                except ValueError:
                    raise AgenticError('arguments', 'Invalid base64 image data') from None
                remaining -= len(data)
                if remaining < 0:
                    raise AgenticError('image_size', 'Image attachments exceed the request size limit')
            parts.append(part)
        result.append({**message, 'content':parts})
    return result
