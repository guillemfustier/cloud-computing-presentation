# Assembles SIMCLOUD.html: template + fonts + console screenshots + the real learning curve.
import base64, json, re
from pathlib import Path
here = Path(__file__).resolve().parent
root = here.parents[1]
tpl = (here / 'template.html').read_text(encoding='utf-8')
fonts = (here.parent / 'src' / 'vendor' / 'fonts.inline.css').read_text(encoding='utf-8')
demo = (root / '92-CLOUD-CONSOLE' / 'src' / 'demo.js').read_text(encoding='utf-8')
curve = json.loads(re.search(r'const CURVE = (\[\[.*?\]\])', demo).group(1))
out = tpl.replace('/*@@FONTS@@*/', fonts).replace('@@CURVE@@', json.dumps([[r[0], r[2]] for r in curve]))
out = re.sub(r'@@IMG:([\w-]+)@@', lambda m: 'data:image/jpeg;base64,' + base64.b64encode((here / 'img' / (m.group(1) + '.jpg')).read_bytes()).decode(), out)
dst = here.parent / 'SIMCLOUD.html'
dst.write_text(out, encoding='utf-8')
print(dst, round(dst.stat().st_size / 1e6, 2), 'MB')
