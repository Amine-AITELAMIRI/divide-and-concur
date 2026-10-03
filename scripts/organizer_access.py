"""Open a migrated project's private link locally, without printing the secret."""
import argparse,json,os,webbrowser
from pathlib import Path
parser=argparse.ArgumentParser(description='Recover a private link for a project created before account-free access.')
parser.add_argument('project_id',nargs='?');args=parser.parse_args()
root=Path(os.environ.get('ORGANIZER_DATA_DIR',Path(__file__).resolve().parents[1]/'.data'))
path=root/'private-management-links.json'
links=json.loads(path.read_text()) if path.exists() else []
if not args.project_id:
    for p in links:print(p['id'],p['name'])
    print('Run this command with a project ID to open its private link. New projects use the link saved in your browser.')
else:
    p=next((p for p in links if p['id']==args.project_id),None)
    if not p:raise SystemExit('No legacy recovery link for that project.')
    webbrowser.open('http://127.0.0.1:'+os.environ.get('ORGANIZER_PORT','8765')+p['url'])
