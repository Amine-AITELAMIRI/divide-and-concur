"""Single process deployment entrypoint with a durable volume and explicit hosts."""
import os
import uvicorn
host=os.environ.get('RENDER_EXTERNAL_HOSTNAME')
if host and not os.environ.get('ORGANIZER_ALLOWED_HOSTS'):os.environ['ORGANIZER_ALLOWED_HOSTS']=host
if not os.environ.get('ORGANIZER_ALLOWED_HOSTS'):
    raise SystemExit('Set ORGANIZER_ALLOWED_HOSTS to the public hostname before deployment.')
if os.environ.get('ORGANIZER_SECURE_COOKIES')!='1':
    raise SystemExit('Hosted organizer access requires secure cookies and HTTPS.')
uvicorn.run('backend.main:app',host='0.0.0.0',port=int(os.environ.get('PORT','8080')),workers=1,access_log=False,proxy_headers=False)
