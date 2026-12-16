"""Build the self-contained WebView document from the same files used on the web."""
import base64
import json
import re
import subprocess
from pathlib import Path

MOBILE = Path(__file__).resolve().parent
WEB = MOBILE.parent / "frontend"
BACKEND_URL = "https://anything-to-audio-am.vercel.app"


def build_html():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    version = json.loads((MOBILE / "app.json").read_text())["expo"]["version"]
    icon = base64.b64encode((MOBILE / "assets/icon_192.png").read_bytes()).decode()
    html = html.replace('"assets/icon.png"', f'"data:image/png;base64,{icon}"')

    # No external stylesheets blocking boot in a WebView with poor connectivity.
    html = re.sub(r'<link [^>]*href="https://fonts\.[^>]*>', '', html)
    html = re.sub(r'<div class="hero-apk-badge-wrapper">.*?</div>', '', html, flags=re.S)
    html = re.sub(r'<a [^>]*id="btnDirectDownloadApk"[^>]*>.*?</a>', '', html, flags=re.S)
    html = re.sub(r'<footer class="app-footer">.*?</footer>',
                  f'<footer class="app-footer">SonicAM {version} · Song recognition requires internet</footer>',
                  html, flags=re.S)

    # System file chooser grants read access to just the selected document.
    html = re.sub(r'(<input type="file"[^>]*accept=)"[^"]*"', r'\1"audio/*,video/*"', html)
    html = html.replace("<body>", '<body class="is-mobile-app">')
    css = (WEB / "css/styles.css").read_text(encoding="utf-8")
    html = html.replace('<link rel="stylesheet" href="css/styles.css">', f'<style>{css}</style>')

    clip_js = subprocess.check_output([
        "node", "-e",
        """process.stdout.write(require('esbuild').buildSync({
          entryPoints: ['audio-clip.js'], bundle: true, write: false, minify: true,
          target: 'chrome80', format: 'iife', legalComments: 'inline',
        }).outputFiles[0].text)""",
    ], cwd=MOBILE, encoding="utf-8")

    # Keep the optional media parser isolated so older WebViews can still
    # open the app, use the microphone, search and upload files.
    bootstrap = (
        f'<script>window.SONICAM_IS_MOBILE_APP=true;'
        f'window.SONICAM_BACKEND_URL={json.dumps(BACKEND_URL)};</script>'
        f'<script>{clip_js}</script>'
    )
    for name in ("visualizer", "recognition", "app"):
        marker = f'<script src="js/{name}.js"></script>'
        if html.count(marker) != 1:
            raise ValueError(f"Missing or duplicate script: {marker}")
        js = (WEB / f"js/{name}.js").read_text(encoding="utf-8")
        html = html.replace(marker, (bootstrap if name == "visualizer" else "") + f'<script>{js}</script>')
    if re.search(r'<script [^>]*src=|<link [^>]*rel="stylesheet"', html):
        raise ValueError("External dependencies remain in the mobile bundle.")
    return html


if __name__ == "__main__":
    dest = MOBILE / "assets/bundled_html.js"
    module = (f"export const BACKEND_URL = {json.dumps(BACKEND_URL)};\n"
              f"export const BUNDLED_HTML = {json.dumps(build_html())};\n")
    dest.write_text(module, encoding="utf-8")
    print(f"Bundled {len(module):,} bytes for the WebView.")
