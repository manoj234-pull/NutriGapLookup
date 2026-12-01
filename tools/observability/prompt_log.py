"""Small local prompt log helpers. No model calls and no inferred correctness."""
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path


def text_hash(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def save_private_model_run(folder, run_id, calls):
    """Private app calls stay out of public benchmark notebooks and submissions."""
    if not re.fullmatch(r'[A-Za-z0-9_-]+', run_id):
        raise ValueError('Invalid model run ID.')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder/(run_id+'.json')
    data = {'run_id': run_id, 'created_at': datetime.now(timezone.utc).isoformat(),
            'workflow': 'manual_diary', 'calls': calls, 'accuracy_percent': None,
            'note': 'Call evidence only. No independent expected answer is attached; this is not an accuracy score.'}
    # Exclusive creation preserves the original run for later comparison.
    with path.open('x', encoding='utf-8') as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write('\n')
    return path
