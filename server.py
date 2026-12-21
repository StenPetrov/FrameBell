import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import subprocess
import tempfile
import time
import zipfile
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit

import cv2
import stripe
from fastapi import Depends, FastAPI, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from media import label_suffix, process_segments

DB = os.getenv('DATABASE', 'framebell.sqlite')
SITE = os.getenv('SITE_URL', 'http://localhost:8000').rstrip('/') + '/'
LOCAL_PRO_HASH = os.getenv('LOCAL_PRO_EMAIL_SHA256', '').strip().lower()
PRICE = os.getenv('STRIPE_PRICE_ID')
stripe.api_key = os.getenv('STRIPE_SECRET_KEY')
stripe.default_http_client = stripe.RequestsClient(timeout=12)
app = FastAPI(title='FrameBell API', docs_url='/api/docs')
app.add_middleware(CORSMiddleware, allow_origins=['/'.join(SITE.split('/')[:3])],
                   allow_methods=['GET', 'POST'], allow_headers=['Authorization', 'Content-Type'],
                   expose_headers=['X-FrameBell-Filename'])


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    # Never echo credentials in validation responses.
    detail = ('Enter a valid email and a password of 12 to 256 characters.'
              if request.url.path.startswith('/api/auth/') else 'Check the uploaded clips and trim options.')
    return JSONResponse({'detail': detail}, status_code=422)


@contextmanager
def database():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.executescript("""
              CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY, email TEXT UNIQUE, salt BLOB, password BLOB, customer TEXT);
              CREATE TABLE IF NOT EXISTS tokens (
                digest BLOB PRIMARY KEY, user_id INTEGER, expires INTEGER);
            """)
            yield conn
    finally:
        conn.close()


class Credentials(BaseModel):
    email: str = Field(pattern=r'^[^@\s]+@[^@\s]+\.[^@\s]+$', max_length=254)
    password: str = Field(min_length=12, max_length=256)


def digest(value):
    return hashlib.sha256(value.encode()).digest()


@app.post('/api/auth/{action}')
def authenticate(action: Literal['register', 'login'], data: Credentials):
    email = data.email.lower()
    with database() as conn:
        row = conn.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
        salt = row['salt'] if row else secrets.token_bytes(16)
        password = hashlib.scrypt(data.password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=2**28)
        if action == 'register':
            try:
                uid = conn.execute('INSERT INTO users(email,salt,password) VALUES(?,?,?)',
                                   (email, salt, password)).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409, 'Email already registered.')
        elif row and hmac.compare_digest(row['password'], password):
            uid = row['id']
        else:
            raise HTTPException(401, 'Incorrect email or password.')
        token = secrets.token_urlsafe(32)
        conn.execute('DELETE FROM tokens WHERE expires<=?', (int(time.time()),))
        conn.execute('INSERT INTO tokens VALUES(?,?,?)', (digest(token), uid, int(time.time())+2592000))
    return {'token': token}


def account(authorization: str = Header('')):
    if not authorization:
        return None
    scheme, _, token = authorization.partition(' ')
    with database() as conn:
        row = conn.execute("""SELECT id,email,customer FROM users JOIN tokens ON id=user_id
                              WHERE digest=? AND expires>?""", (digest(token), time.time())).fetchone()
    if scheme.lower() != 'bearer' or not row:
        raise HTTPException(401, 'Invalid or expired token. Sign in again.')
    return row


@app.post('/api/logout')
def logout(user=Depends(account), authorization: str = Header('')):
    with database() as conn:
        conn.execute('DELETE FROM tokens WHERE digest=?', (digest(authorization.partition(' ')[2]),))
    return {'ok': True}


@contextmanager
def billing():
    if not PRICE or not stripe.api_key:
        raise HTTPException(503, 'Stripe is not configured on this server.')
    try:
        yield
    except stripe.StripeError:
        raise HTTPException(502, 'Cannot reach billing. Please try again.')


def local_pro(user):
    # A test image must still be explicitly enabled at runtime.
    return (user is not None and os.getenv('ENABLE_LOCAL_PRO') == '1'
            and urlsplit(SITE).hostname in {'localhost', '127.0.0.1', '::1'}
            and LOCAL_PRO_HASH.isascii()
            and hmac.compare_digest(digest(user['email'].lower()).hex(), LOCAL_PRO_HASH))


def pro(user):
    if local_pro(user):
        return True
    if not user or not user['customer']:
        return False
    with billing():
        subscriptions = stripe.Subscription.list(customer=user['customer'], price=PRICE,
                                                  status='active', limit=1)
        return bool(subscriptions.data)


@app.get('/api/me')
def me(user=Depends(account)):
    if not user:
        raise HTTPException(401, 'Sign in first.')
    return {'email': user['email'], 'pro': pro(user), 'local_pro': local_pro(user)}


@app.post('/api/billing')
def checkout(user=Depends(account)):
    if not user:
        raise HTTPException(401, 'Sign in first.')
    if local_pro(user):
        raise HTTPException(409, 'Local Pro access is active. No subscription is needed.')
    with billing():
        customer = user['customer']
        if not customer:
            customer = stripe.Customer.create(email=user['email'],
                                              idempotency_key='framebell-'+digest(user['email'])).id
            with database() as conn:
                conn.execute('UPDATE users SET customer=? WHERE id=?', (customer, user['id']))
        if pro(user):
            session = stripe.billing_portal.Session.create(customer=customer, return_url=SITE+'#trim')
        else:
            session = stripe.checkout.Session.create(
                customer=customer, mode='subscription', line_items=[{'price': PRICE, 'quantity': 1}],
                success_url=SITE+'#trim', cancel_url=SITE+'#trim')
        return {'url': session.url}


def download_stem(filename, index):
    # Use the client name only for display, never as a temporary path.
    leaf = (filename or '').replace('\\','/').split('/')[-1]
    stem = re.sub(r'[<>:"|?*\x00-\x1f\x7f]', '_', Path(leaf).stem)
    stem = stem.encode('utf8')[:180].decode('utf8','ignore').strip(' .') or f'clip-{index}'
    if re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?',stem):
        stem = '_'+stem
    return stem


def media_parts(outputs, boundary):
    # Browsers parse the parts as Files for individual download links.
    for path, name in outputs:
        kind = 'video/mp4' if path.suffix=='.mp4' else 'audio/flac'
        yield (f'--{boundary}\r\nContent-Disposition: form-data; name="clips"; filename="{name}"\r\n'
               f'Content-Type: {kind}\r\n\r\n').encode()
        with path.open('rb') as stream:
            while block := stream.read(1024*1024):
                yield block
        yield b'\r\n'
    yield f'--{boundary}--\r\n'.encode()


@app.post('/api/trim')
def trim(clips: list[UploadFile], edge: Literal['start', 'end'] = Form('end'),
         embed: bool = Form(False), split: bool = Form(False), media_only: bool = Form(False),
         user=Depends(account)):
    """Return paired media and JSON files in a ZIP, or the media alone."""
    if len(clips) > 10:
        raise HTTPException(413, 'Maximum 10 clips.')
    if (len(clips) > 1 or embed or split) and not pro(user):
        raise HTTPException(403, 'An active Pro subscription is required.')
    temp = tempfile.TemporaryDirectory()
    root = Path(temp.name)
    archive = root / 'framebell.zip'
    total = 0
    outputs = []
    used = set()
    try:
        with (nullcontext() if media_only else zipfile.ZipFile(archive, 'w')) as bundle:
            for index, clip in enumerate(clips, 1):
                base = download_stem(clip.filename, index)
                path = root / f'clip-{index}.input'
                with path.open('wb') as dest:
                    while block := clip.file.read(1024*1024):
                        total += len(block)
                        if total > 1024**3:
                            raise HTTPException(413, 'Batch exceeds 1 GiB.')
                        dest.write(block)
                try:
                    for output, meta in process_segments(path, edge, embed, split):
                        take = f"-take-{meta['take']:03d}" if split else ''
                        suffix = take + (label_suffix(meta['label']) if meta['label']!='?' else '')
                        stem = base+suffix
                        number = 1
                        while stem.casefold() in used:
                            number += 1
                            stem = f'{base}-{number}{suffix}'
                        used.add(stem.casefold())
                        name = stem+output.suffix
                        outputs.append((output,name))
                        if bundle is not None:
                            bundle.write(output, name)
                            record = dict(input=clip.filename, output=name, **meta)
                            bundle.writestr(stem+'.json', json.dumps(record,indent=2))
                            output.unlink()
                except ValueError as exc:
                    raise HTTPException(422, f'Clip {index} · {exc}')
                except (subprocess.SubprocessError, cv2.error):
                    raise HTTPException(422, f'Clip {index} · Unsupported media or processing timeout.')
                path.unlink()
        cleanup = BackgroundTask(temp.cleanup)
        if media_only and len(outputs)>1:
            boundary = secrets.token_hex(24)
            return StreamingResponse(media_parts(outputs,boundary),background=cleanup,
                                     media_type=f'multipart/form-data; boundary={boundary}')
        if media_only:
            result, filename = outputs[0]
        else:
            result = archive
            filename = (Path(outputs[0][1]).stem if len(outputs)==1 else 'framebell-split' if split else 'framebell')+'.zip'
        return FileResponse(result, filename=filename, headers={'X-FrameBell-Filename': quote(filename)},
                            background=cleanup)
    except BaseException:
        temp.cleanup()
        raise


app.mount('/', StaticFiles(directory='docs', html=True))
