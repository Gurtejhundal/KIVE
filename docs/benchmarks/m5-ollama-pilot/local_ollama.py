"""Local-only KIVE pilot. No connection to existing Ollama installations."""
import os, time, json, subprocess, sys, urllib.request, socket
from pathlib import Path
from contextlib import contextmanager

BASE = Path(__file__).resolve().parent / 'ollama-local'
MODEL = "qwen2.5-coder:1.5b"
http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def api(route, body=None, timeout=90):
    request = urllib.request.Request('http://127.0.0.1:11439/api/'+route,
            None if body is None else json.dumps(body).encode(), {'Content-Type':'application/json'})
    with http.open(request, timeout=timeout) as resp:
        return json.load(resp)

@contextmanager
def local_server():
    with socket.socket() as s:
        s.bind(('127.0.0.1',11439))
    env = {k:os.environ[k] for k in ['SYSTEMROOT','WINDIR','PATH','TEMP','TMP'] if k in os.environ}
    env.update({k:str(BASE) for k in ['HOME','USERPROFILE','LOCALAPPDATA','APPDATA']})
    env.update(OLLAMA_HOST='127.0.0.1:11439',OLLAMA_NO_CLOUD='1', OLLAMA_MODELS=str(BASE/'models'),
               OLLAMA_NUM_PARALLEL='1', OLLAMA_KEEP_ALIVE='30s')
    with (BASE/'session.log').open('w') as log, subprocess.Popen([BASE/'ollama.exe','serve'],
          creationflags=subprocess.CREATE_NO_WINDOW, env=env, cwd=BASE, stdout=log,stderr=log) as server:
        try:
            for _ in range(60):
                if server.poll() is not None:
                    raise RuntimeError("local service exited")
                try:
                    print(api('version'),flush=True)
                    break
                except OSError:
                    time.sleep(.25)
            else:
                raise TimeoutError()
            yield
        finally:
            server.terminate()

if __name__=='__main__':
    with local_server():
        print(api('pull',{'model':MODEL,'stream':False},timeout=480))
        print(api('tags'))
