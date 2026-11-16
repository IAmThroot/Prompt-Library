"""Disposable browser smoke harness for the real extension modules and HTTP routes.

Requires aiohttp and Pillow. Run manually, then open http://127.0.0.1:8189/ .
This supplies a small ComfyUI API adapter, not a complete ComfyUI installation.
All data is stored in a temporary library and removed when the server stops.
"""
import importlib
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import types

from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]

HTML = '''<!doctype html><html><head><meta charset="utf-8"><title>Prompt Library smoke test</title>
<style>body{font:14px sans-serif;background:#222;color:#eee;padding:16px}button{padding:8px;margin:4px}#sidebar{width:620px;height:650px;border:1px solid #777}#metrics{white-space:pre-wrap}</style></head>
<body><h1>Prompt Library disposable smoke test</h1>
<p>Real extension and backend; simulated ComfyUI host. No production library is used.</p>
<a href="/?legacy=1">Legacy interface</a> <a href="/">Sidebar interface</a>
<div id="commands"></div><button id="toggle">Hide sidebar</button><button id="sample">Sample memory</button>
<pre id="metrics"></pre><div id="sidebar"></div>
<script type="module">
window.smoke = { requests: 0, status: 0, samples: [] };
await import('/extensions/prompt_library/prompt_library.js');
const sidebar = document.getElementById('sidebar');
document.getElementById('toggle').onclick = (event) => {
  sidebar.hidden = !sidebar.hidden;
  event.target.textContent = sidebar.hidden ? 'Show sidebar' : 'Hide sidebar';
};
function metrics() {
 const m = window.smoke;
 document.getElementById('metrics').textContent = JSON.stringify({requests:m.requests,statusRequests:m.status,
 panels:document.querySelectorAll('.pl-root').length,dialogs:document.querySelectorAll('[role=dialog]').length,
 images:document.querySelectorAll('.pl-root img').length,heapBytes:performance.memory?.usedJSHeapSize ?? 'Unavailable',samples:m.samples}, null, 2);
}
document.getElementById('sample').onclick = () => { window.smoke.samples.push(performance.memory?.usedJSHeapSize ?? null); metrics(); };
setInterval(metrics,1000); metrics();
</script></body></html>'''

APP = '''export const app = {
 graph: {}, canvas: {selected_nodes:{}},
 registerExtension(extension) {
   for (const command of extension.commands || []) {
     const button = document.createElement('button'); button.textContent = command.label;
     button.onclick = command.function; document.getElementById('commands').append(button);
   }
   extension.setup.call(extension);
 },
 graphToPrompt: async () => ({output:{'1':{class_type:'CLIPTextEncode',inputs:{text:'Browser smoke workflow'}}},workflow:{nodes:[],version:0.4}})
};
if (!location.search.includes('legacy')) app.extensionManager = {registerSidebarTab(tab) {tab.render(document.getElementById('sidebar'));}};
'''
API = '''export const api = {
 apiURL: (path) => path,
 fetchApi: (path, options) => {window.smoke.requests++;if(path.includes('/status'))window.smoke.status++;return fetch(path,options);}
};'''


def main():
    with tempfile.TemporaryDirectory(prefix='prompt-library-browser-') as temporary:
        folder = Path(temporary)
        output = folder/'output'
        output.mkdir()
        package = types.ModuleType('_prompt_library_smoke')
        package.__path__ = [str(ROOT)]
        sys.modules[package.__name__] = package
        folders = types.ModuleType('folder_paths')
        folders.get_user_directory = lambda: str(folder/'user')
        folders.get_output_directory = lambda: str(output)
        sys.modules['folder_paths'] = folders
        server = types.ModuleType('server')
        registry = web.RouteTableDef()
        application = web.Application()
        server.PromptServer = types.SimpleNamespace(instance=types.SimpleNamespace(routes=registry, app=application))
        sys.modules['server'] = server
        db = importlib.import_module(package.__name__+'.db')
        db.init()
        library = importlib.import_module(package.__name__+'.library')
        library.update_settings({'capture_enabled': False, 'backup_enabled': False})
        routes = importlib.import_module(package.__name__+'.routes')
        service = importlib.import_module(package.__name__+'.service')
        for number in range(60):
            db.save_prompt({'positive': f'Browser test prompt {number}: landscape and soft light', 'negative': 'blur'}, title=f'Sample {number}')
        application.add_routes(registry)
        async def home(request):
            return web.Response(text=HTML, content_type='text/html')
        async def script(request):
            return web.Response(text=APP if request.match_info['name']=='app' else API, content_type='text/javascript')
        application.router.add_get('/', home)
        application.router.add_get('/scripts/{name}.js', script)
        application.router.add_static('/extensions/prompt_library/', ROOT/'web')
        async def pulse(app):
            loop = asyncio.get_running_loop()
            def wake():
                loop.call_later(.01, wake)
            wake()
        application.on_startup.append(pulse)
        application.on_startup.append(service.startup)
        application.on_shutdown.append(service.cleanup)
        application.on_cleanup.append(service.cleanup)
        web.run_app(application, host='127.0.0.1', port=8189)


if __name__ == '__main__':
    main()
