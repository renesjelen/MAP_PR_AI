"""Only runs the two known example implementations, outside the mapper."""
import hashlib
import json
from pathlib import Path
import reference
import candidate

root = Path(__file__).parent
suite = (root/'suite.json').read_bytes()
for module in (reference, candidate):
    file = Path(module.__file__)
    result = dict(schema=1, suite_sha256=hashlib.sha256(suite).hexdigest(),
                  implementation=module.__name__, build_path=file.name,
                  build_sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                  results={k:module.size(v['input']) for k,v in json.loads(suite)['cases'].items()})
    (root/(module.__name__+'.json')).write_text(json.dumps(result, indent=2)+'\n', encoding='utf8', newline='')
