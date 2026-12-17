"""Map a request to a frozen connection, model and reasoning configuration."""
from dataclasses import replace
from threading import RLock
from backend.domain.model_catalog import PROVIDERS, detect, capability
from backend.domain.models import StudyError, new_id


class ModelRouter:
    def __init__(self, store, registry, manager):
        self.store, self.registry, self.manager = store, registry, manager
        self.lock = RLock()
        self.detected = {}
        self.refresh()

    def refresh(self):
        with self.lock:
            self.routes = self.store.get('routes') or dict(main='',translate='',explain='',selection_ask='',limit=3)
            self.items = self.store.get('connections')
            self.manager.configure(self.routes['limit'],{k:c['limit'] for k,c in self.items.items()})

    def connections(self, snapshot=None):
        snapshot = snapshot or self.registry.snapshot()
        result = {}
        for ref, model in snapshot.models.items():
            provider = detect(model)
            if provider not in PROVIDERS:
                continue
            item = {k:model[k] for k in ('model','context_window','context_budget','output_tokens')}
            item.update(id=ref, tools=True,stream=True,usage=None,structured=model.get('structured_output')=='json_schema',
                        effort='default',currency='CNY',prices={},responses=False)
            result[ref] = dict(id=ref, name=PROVIDERS[provider][0], provider=provider, base_url=model['base_url'],
                               models=[item],limit=3)
        return {**result,**self.items}

    def secret(self, conn, snapshot):
        legacy = snapshot.models.get(conn['id'])
        if legacy and not conn.get('separate'):
            return legacy.get('api_key','')
        return self.registry.local_key('STUDY_CONNECTION_'+conn['id'].upper())

    def capabilities(self, conn, model):
        base = capability(conn['provider'],model)
        found = self.detected.get((conn['id'],model['id']),{})
        return {**base,**found}

    def probed(self, config, result):
        with self.lock:
            conn = self.connections().get(config['connection_id'])
            if not conn or conn['base_url']!=config['base_url']:
                return
            detected = self.detected.setdefault((conn['id'],config['id']),{})
            for key in ('tools','stream','usage'):
                if result.get(key,{}).get('ok'):
                    detected[key] = True

    def catalog(self, snapshot=None):
        snapshot = snapshot or self.registry.snapshot()
        result = []
        for c in self.connections(snapshot).values():
            models = [dict(m,capabilities=self.capabilities(c,m)) for m in c['models']]
            result.append(dict(c,models=models,configured=bool(self.secret(c,snapshot)),
                               builtin=c['id'] in snapshot.models))
        return dict(connections=result,providers=PROVIDERS,routes=self.routes,
                    default=self.routes['main'] or snapshot.profiles['ask']['model'])

    def save_connection(self, data, secret, key=None):
        with self.lock:
            original = self.connections().get(key)
            if key and not original:
                raise StudyError('连接不存在。',404)
            key = key or new_id()
            data['id'] = key
            if original and original.get('separate'):
                data['separate'] = True
            if original and (original['base_url'].rstrip('/') != data['base_url'].rstrip('/') or original['provider']!=data['provider']):
                if not secret:
                    raise StudyError('更改接口地址或厂商后请重新输入密钥。')
                data['separate'] = True
            old = {m['id'] for m in original['models']} if original else set()
            seen = set()
            for m in data['models']:
                if not m['id']:
                    m['id'] = new_id()
                elif m['id'] not in old:
                    raise StudyError('模型标识无效。')
                if m['id'] in seen:
                    raise StudyError('模型标识重复。')
                seen.add(m['id'])
                if m['effort'] not in ['default',*capability(data['provider'],m)['levels']]:
                    raise StudyError('模型不支持此推理档位。')
                if m['responses'] and data['provider']!='openai':
                    raise StudyError('仅 OpenAI 连接可使用 Responses。')
            if len({m['model'] for m in data['models']})!=len(seen):
                raise StudyError('同一连接的模型名称不能重复。')
            if key in self.registry.snapshot().models and key not in seen:
                raise StudyError('本地配置文件引用的基础模型必须保留。')
            if (old-seen).intersection(self.routes.values()):
                raise StudyError('请先更改使用该模型的功能配置。')
            if secret:
                if key in self.registry.snapshot().models and not data.get('separate'):
                    self.registry.save_api_key(key, secret)
                else:
                    self.registry.save_api_key(None,secret,connection_env='STUDY_CONNECTION_'+key.upper())
            self.detected = {pair:v for pair,v in self.detected.items() if pair[0]!=key}
            self.store.save('connections',{**self.items,key:data})
            self.refresh()
            return key

    def remove(self,key):
        with self.lock:
            if key in self.registry.snapshot().models or key not in self.items:
                raise StudyError('无法移除本地配置文件引用的连接或不存在的连接。')
            if any(m['id'] in self.routes.values() for m in self.items[key]['models']):
                raise StudyError('请先更改使用该连接的功能配置。')
            self.store.save('connections',{k:v for k,v in self.items.items() if k!=key})
            self.refresh()

    def resolve(self, ref, snapshot, effort=None, needs_tools=False):
        for c in self.connections(snapshot).values():
            for m in c['models']:
                if m['id'] != ref:
                    continue
                if needs_tools and m.get('tools') is False:
                    raise StudyError('此功能需要支持工具调用的模型，请更换模型。',409)
                caps = self.capabilities(c,m)
                if effort and effort not in ['default',*caps['levels']]:
                    raise StudyError('当前模型不支持此推理强度，请重新选择。')
                config = dict(snapshot.models.get(ref,{}),**m,adapter=c['provider'],base_url=c['base_url'],
                              connection_id=c['id'],connection_name=c['name'],api_key=self.secret(c,snapshot))
                config['effort'] = effort or m['effort']
                for k in ('stream','usage','tools'):
                    if m.get(k) is None:
                        config[k] = caps[k]
                config['structured_output'] = 'json_schema' if m.get('structured') else None
                return config
        raise StudyError('已配置的模型不存在，请重新选择模型。',409)

    def preferences(self, course, snapshot=None):
        snapshot = snapshot or self.registry.snapshot()
        pref = self.store.get('course:'+course)
        ref = pref.get('model_id') or self.routes['main'] or snapshot.profiles['ask']['model']
        return dict(model_id=ref,efforts=pref.get('efforts',{}),inherited=not pref.get('model_id'))

    def choose(self, course, ref, effort):
        with self.lock:
            snap = self.registry.snapshot()
            pref = self.preferences(course,snap)
            if ref:
                config = self.resolve(ref,snap,effort,True)
                if not config['api_key']:
                    raise StudyError('请先配置此连接的密钥。')
                if effort:
                    pref['efforts'][ref] = effort
            self.store.save('course:'+course,dict(model_id=ref,efforts=pref['efforts']))
            return self.preferences(course,snap)

    def set_routes(self, routes):
        with self.lock:
            snapshot = self.registry.snapshot()
            for key, ref in routes.items():
                if key!='limit' and ref:
                    self.resolve(ref,snapshot,needs_tools=key!='translate')
            self.store.save('routes',routes)
            self.refresh()

    def generator(self,snapshot,action,course,run_id):
        if action in snapshot.profiles:
            ref = snapshot.profiles[action]['model']
            cfg = self.resolve(ref,snapshot)
            cfg.update(_course_id=course,_run_id=run_id,_action=action)
            return replace(snapshot,models={**snapshot.models,ref:cfg})
        return snapshot

    def route(self, snapshot, request):
        action = request.action
        name = 'selection_ask' if action=='ask' and not request.persist else 'main' if action=='ask' else 'explain' if action=='explain_detail' else action
        pref = self.preferences(request.course_id,snapshot)
        if name=='summary':
            ref = snapshot.profiles[action]['model']
        else:
            ref = self.routes.get(name) if name!='main' else None
        effort = None if ref else pref['efforts'].get(pref['model_id'])
        ref = ref or pref['model_id']
        cfg = self.resolve(ref,snapshot,effort,action not in ('translate','summary'))
        profile = dict(snapshot.profiles[action],model=ref)
        return replace(snapshot,models={**snapshot.models,ref:cfg},profiles={**snapshot.profiles,action:profile})
