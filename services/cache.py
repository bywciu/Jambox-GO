import json
import os
import tempfile
from pathlib import Path


def load_json(file_path):
    with open(file_path, 'r', encoding='utf-8') as file:
        return json.load(file)

def save_json(file_path, value):
    file_path = Path(file_path)
    file_path.parent.mkdir(parents=True, exist_ok=True)

    temp = tempfile.NamedTemporaryFile(dir=file_path.parent, mode='w', encoding='utf-8', delete=False)
    try:
        with temp:
            json.dump(value, temp, ensure_ascii=False)
        os.replace(temp.name, file_path)
    finally:
        Path(temp.name).unlink(missing_ok=True)
