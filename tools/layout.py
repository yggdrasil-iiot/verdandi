"""Resolve historical paths without modifying preserved experiment evidence."""
import json, os, re
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = Path(os.environ.get('VERDANDI_ARCHIVE_DIR') or json.loads((ROOT / 'config/archive-location.json').read_text(encoding='utf-8-sig'))['default_root'])
MAPPING = json.loads((ROOT / 'config/legacy-paths.json').read_text(encoding='utf-8-sig'))
def archived(path):
    normalized = re.sub(r'^[A-Za-z]:/Users/[^/]+/.+/Temp(?=/eidos-)', '<legacy-temp>', str(path).replace('\\', '/'))
    for old, new in sorted(MAPPING.items(), key=lambda item: -len(item[0])):
        prefix = old.replace('\\', '/')
        if normalized == prefix or normalized.startswith(prefix + '/'):
            return resolve_reference(ARCHIVE / new / normalized[len(prefix):].lstrip('/'))
    raise ValueError(f'Unmapped historical path: {path}')

def resolve_reference(path):
    path = Path(path)
    if path.exists(): return path
    ref = path.with_name(path.name + '.ref.json')
    if ref.exists():
        return ARCHIVE / json.loads(ref.read_text(encoding='utf-8'))['canonical']
    return path
