"""Optional read-only stdio server. Starts only on explicit invocation."""
import json
from pathlib import Path
import sys

if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))

from team_tools import query
from team_rig import require


def rpc(root,msg):
    if 'id' not in msg:
        return None
    response = dict(jsonrpc='2.0',id=msg['id'])
    try:
        method = msg['method']
        if method=='initialize':
            result = dict(protocolVersion='2025-06-18',capabilities=dict(tools={}),
                          serverInfo=dict(name='openrig-project',version='1.0.0'))
        elif method=='ping':
            result = {}
        elif method=='tools/list':
            tools = []
            for name,field in [('project_files',None),('read_source','path'),('read_skill','name')]:
                props = {field:{'type':'string'}} if field else {}
                if name!='read_skill':
                    props['offset'] = dict(type='integer',minimum=0)
                tools.append(dict(name=name,description='Read-only project '+name,inputSchema=dict(
                    type='object',properties=props,required=[field] if field else [],additionalProperties=False)))
            result = dict(tools=tools)
        elif method=='tools/call':
            params = msg['params']
            value = query(root,params['name'],params.get('arguments',{}))
            result = dict(content=[dict(type='text',text=json.dumps(value,ensure_ascii=False))])
        else:
            return dict(response,error=dict(code=-32601,message='Method not found'))
        return dict(response,result=result)
    except Exception:
        return dict(response,error=dict(code=-32602,message='Invalid or unavailable project input'))


if __name__=='__main__':
    import projects
    import localrig
    localrig.local_only()
    path = Path(sys.argv[1]).resolve(strict=True)
    require(str(path) in projects.load()[1],'등록된 프로젝트 필요')
    for line in sys.stdin:
        try:
            answer = rpc(path,json.loads(line))
        except Exception:
            answer = dict(jsonrpc='2.0',id=None,error=dict(code=-32700,message='Parse error'))
        if answer is not None:
            print(json.dumps(answer),flush=True)
