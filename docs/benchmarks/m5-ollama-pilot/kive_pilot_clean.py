"""Bounded local agent pilot. Run from this checkout only after a release build."""
from __future__ import annotations
import contextlib, hashlib, json, random, sys, tempfile, time
from pathlib import Path
from local_ollama import api, MODEL, local_server
from blake3 import blake3

target = Path(__file__).resolve().parent
repo = target.parent
sys.path.insert(0, str(repo/'benchmarks'/'m5'))
from runner import verify_evidence, make_mcp_args
from stdio_client import KiveMcpSession

arms = ['A_native','E_file_cache','B_kive_fresh_scoped','C_kive_persistent_scoped','F_kive_minimal_tiered']
binary = target/'release'/'kive-mcp.exe'
seed = 5368945
digest = 'd7372fd828518a4d38b1eb196c673c31a85f2ed302b3d1e406c4c2d1b64a0668'
rng = random.Random(seed)
options = dict(temperature=0, seed=seed, num_predict=48, num_ctx=4096, num_thread=6)
budget = 20*4
attempts = 0
def chat(messages,actions):
    global attempts
    assert attempts < budget
    attempts += 1
    schema = dict(type='object',properties=dict(action=dict(type='string',enum=actions),
            value={'type':['integer','null']}), required=['action','value'],additionalProperties=False)
    r = api('chat',dict(model=MODEL,stream=False,messages=messages,format=schema,options=options))
    if r.get('done_reason') != 'stop':
        raise RuntimeError('incomplete model answer')
    return r

def run(agent, phase, expected):
    arm, root, client, cache = agent
    reads = ['session.py','settings.py']
    actions = ['inspect_fact'] if client else reads.copy()
    system = ('Use the available tools to determine the exact integer session.TTL_SECONDS in Python. '
              'Use current sources only. Follow imports. After collecting the evidence, choose answer and give the integer value. '
              'If a required file is missing or status is unknown, answer with null. '
              'For any tool action set value to null. ' +
              ('The inspect_fact action checks the symbol and returns the value and supporting sources.' if client else
               'Choose a filename as the action to read that file. Read both before answering.'))
    messages = [dict(role='system',content=system),dict(role='user',content='What is session.TTL_SECONDS now?')]
    trace = []
    seen = set()
    valid = False
    hits = 0
    response_bytes = 0
    started = time.perf_counter()
    for i in range(4):
        allowed = actions+(['answer'] if i else [])
        r = chat(messages,allowed)
        m = r['message']
        choice = json.loads(m['content'])
        action = choice['action']
        if action not in allowed:
            raise ValueError('invalid action')
        trace.append(dict(choice=choice, prompt=r['prompt_eval_count'],generated=r['eval_count'],
                          duration_ns=r['total_duration']))
        if action == 'answer':
            value = choice['value']
            correct = type(value) is type(expected) and value == expected
            if not client:
                valid = seen == set(reads)
            return dict(arm=arm,phase=phase,expected=expected,value=value,correct=correct,
                        grounded=valid,cache_hits=hits,response_bytes=response_bytes,trace=trace,
                        ms=round(1000*(time.perf_counter()-started),2))
        actions.remove(action)
        # Sensitivity run: discard model guesses made before seeing tool output.
        messages.append(dict(role="assistant",content=json.dumps(dict(action=action,value=None),separators=(',',':'))))
        if client:
            name, args = ('kive',{'q':'session.TTL_SECONDS','e':True}) if arm.startswith('F') else (
                    'inspect_fact',{'symbol':'session.TTL_SECONDS'})
            data,_,_,_ = client.call_tool(name,args)
            if expected is None:
                valid = data['status']=='unknown' and 'value' not in data and not data.get('evidence')
            else:
                valid = data['status']=='verified' and data.get('value')==expected and verify_evidence(
                    root,data['evidence'],('settings.py','session.py','session.py'))[0]
        else:
            seen.add(action)
            p = root / action
            if p.is_file():
                raw = p.read_bytes()
                fp = blake3(raw).hexdigest()
                if cache is not None and action in cache and fp == cache[action][0]:
                    hits += 1
                    data = cache[action][1]
                else:
                    data = dict(source=raw.decode())
                    if cache is not None:
                        cache[action] = (fp,data)
            else:
                data = dict(error='missing file')
                if cache is not None:
                    cache.pop(action,None)
        text = json.dumps(data,separators=(',',':'))
        response_bytes += len(text.encode())
        trace[-1]['tool_result'] = data
        messages.append(dict(role='user',content=f'Tool result for {action}: {text}'))
    raise ValueError('turn limit')

def pilot():
    output = target / sys.argv[1]
    output.mkdir()
    agents = {}
    with local_server(), contextlib.ExitStack() as stack:
        assert any(m['name']==MODEL and m['digest']==digest for m in api('tags')['models'])
        meta = dict(model=MODEL,digest=digest,version=api('version'),options=options,arms=arms,
                    binary=hashlib.sha256(binary.read_bytes()).hexdigest(),max_calls=budget)
        (output/'meta.json').write_text(json.dumps(meta,indent=2))
        api('generate',dict(model=MODEL,stream=False,options=options))
        for arm in arms:
            d = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=target)))
            root = d/'src'
            root.mkdir()
            (root/'session.py').write_bytes(b'from settings import MINUTES\nTTL_SECONDS = MINUTES * 60\n')
            (root/'settings.py').write_bytes(b'MINUTES = 30\n')
            args = make_mcp_args(arm,root,d/'cache.sqlite',16384,False)
            client = stack.enter_context(KiveMcpSession(binary,args)) if args else None
            agents[arm] = (arm,root,client,{} if arm=='E_file_cache' else None)
        with (output/'results.jsonl').open('x',encoding='utf-8') as sink:
            for phase,expected in [('cold',1800),('repeat',1800),('edit',2700),('delete',None)]:
                order = arms.copy()
                rng.shuffle(order)
                for arm in order:
                    path = agents[arm][1]/'settings.py'
                    if phase=='edit':
                        path.write_bytes(b'MINUTES = 45\n')
                    elif phase=='delete':
                        path.unlink()
                    try:
                        row = run(agents[arm],phase,expected)
                    except Exception as e:
                        row = dict(arm=arm,phase=phase,error=repr(e),correct=False,grounded=False)
                    print(json.dumps(row),file=sink,flush=True)
                    print(phase,arm,row.get('value'),row['correct'],row['grounded'],row.get('error',''),flush=True)
        api('generate',dict(model=MODEL,keep_alive=0,stream=False))
        print('model calls',attempts)

if __name__=='__main__':
    pilot()
