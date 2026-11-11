"""Revalidate private preview bytes after authorization, never at a public CDN."""
import hashlib

from fastapi import Request
from fastapi.responses import Response


def image_response(png: bytes, request: Request):
    etag = '"' + hashlib.sha256(png).hexdigest() + '"'
    headers = {'ETag': etag, 'Cache-Control': 'private, no-cache, must-revalidate'}
    validators = request.headers.get('if-none-match', '').split(',')
    if any(value.strip().removeprefix('W/') in (etag, '*') for value in validators):
        return Response(status_code=304, headers=headers)
    return Response(png, media_type='image/png', headers=headers)
