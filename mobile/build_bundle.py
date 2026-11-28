import re
import base64
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

index_path = ROOT / "frontend" / "index.html"
css_path = ROOT / "frontend" / "css" / "styles.css"
vis_path = ROOT / "frontend" / "js" / "visualizer.js"
app_path = ROOT / "frontend" / "js" / "app.js"
icon_path = ROOT / "mobile" / "assets" / "icon_192.png"
output_path = ROOT / "mobile" / "assets" / "bundled_html.js"

html = index_path.read_text(encoding="utf-8")
css = css_path.read_text(encoding="utf-8")
vis = vis_path.read_text(encoding="utf-8")
app_js = app_path.read_text(encoding="utf-8")

icon_b64 = base64.b64encode(icon_path.read_bytes()).decode("utf-8")
icon_data_uri = f"data:image/png;base64,{icon_b64}"

# 1. Inline icon data URI so assets resolve cleanly offline inside WebView
html = html.replace('href="assets/icon.png"', f'href="{icon_data_uri}"')
html = html.replace('src="assets/icon.png"', f'src="{icon_data_uri}"')

# 2. Remove web-only APK download, GitHub, and HuggingFace elements from standalone mobile APK
html = re.sub(r'<div class="hero-apk-badge-wrapper">.*?</div>\s*', '', html, flags=re.DOTALL)
html = re.sub(r'<a\s+[^>]*id="btnDirectDownloadApk"[^>]*>.*?</a>\s*', '', html, flags=re.DOTALL)
html = re.sub(r'<a\s+[^>]*href="[^"]*SonicAM[^"]*\.apk"[^>]*>.*?</a>\s*', '', html, flags=re.DOTALL)
html = re.sub(r'<a\s+[^>]*href="[^"]*\.apk"[^>]*>.*?</a>\s*', '', html, flags=re.DOTALL)
html = re.sub(r'<a\s+[^>]*href="[^"]*github\.com[^"]*"[^>]*>.*?</a>\s*', '', html, flags=re.DOTALL)
html = re.sub(r'<a\s+[^>]*href="[^"]*huggingface\.co[^"]*"[^>]*>.*?</a>\s*', '', html, flags=re.DOTALL)
html = re.sub(r'<a\s+[^>]*href="[^"]*anything-to-audio-am\.vercel\.app[^"]*"[^>]*>.*?</a>\s*', '', html, flags=re.DOTALL)
html = re.sub(r'<div class="footer-links">.*?</div>\s*', '', html, flags=re.DOTALL)

# 3. Add standalone mobile branding in footer
mobile_footer = """
<div class="mobile-app-branding">
  <div class="mobile-app-badge-pill">
    <span class="pulse-dot"></span>
    <span>SonicAM Mobile Pro</span>
  </div>
  <p class="mobile-version-tag">Professional Neural Audio Recognition Engine • v1.2.5</p>
</div>
"""
html = html.replace('<footer class="app-footer">', f'<footer class="app-footer">\n{mobile_footer}')

# 4. Clean file input accept attribute for Android WebView native file picker
html = html.replace(
    'accept="video/*,audio/*,.mp4,.mkv,.mov,.avi,.webm,.mp3,.wav,.m4a,.flac,.ogg,.aac"',
    'accept="audio/*,video/*"'
)

# 5. Inline CSS and mobile overrides
mobile_css = """
<style>
#btnDirectDownloadApk,
.hero-apk-badge-wrapper,
.hero-apk-badge,
a[href*="SonicAM"],
a[href*=".apk"],
.footer-link[href*="SonicAM"],
.footer-link[href*=".apk"],
a[href*="github.com"],
a[href*="huggingface.co"],
.footer-links,
.dev-link {
  display: none !important;
  visibility: hidden !important;
  height: 0 !important;
  max-height: 0 !important;
  margin: 0 !important;
  padding: 0 !important;
  overflow: hidden !important;
  pointer-events: none !important;
}
</style>
"""
html = html.replace('<link rel="stylesheet" href="css/styles.css">', f'<style>\n{css}\n</style>\n{mobile_css}')

# 6. Mobile bootstrap script prior to app logic
helper_script = """
<script>
window.SONICAM_IS_MOBILE_APP = true;
window.SONICAM_BACKEND_URL = window.SONICAM_BACKEND_URL || 'https://anything-to-audio-am.vercel.app';
if (document.body) {
  document.body.classList.add('is-mobile-app');
}
</script>
"""

# 7. Inline JS cleanly
html = html.replace('<script src="js/visualizer.js"></script>', '')
html = html.replace(
    '<script src="js/app.js"></script>',
    f'{helper_script}\n<script>\n{vis}\n\n{app_js}\n</script>'
)

# 8. Export as JS module
js_module = f"export const BUNDLED_HTML = {json.dumps(html)};\n"
output_path.parent.mkdir(parents=True, exist_ok=True)
output_path.write_text(js_module, encoding="utf-8")

print(f"Bundle successfully created: {output_path} ({len(js_module)} bytes)")
