"""Provider registration. Credentials and transport never reach domain or UI."""
import asyncio
from backend.domain.models import StudyError
from backend.domain.model_catalog import PROVIDERS
from .metering import measured

class RegisteredModelGateway:
    def __init__(self):
        self.manager = self.store = self.normalize = None
        self.adapters = dict.fromkeys(PROVIDERS,self._native)

    def attach(self, manager, store, normalize):
        self.manager, self.store, self.normalize = manager, store, normalize

    def register(self, name, factory):
        self.adapters[name] = factory

    def create(self, model):
        if not model.get("api_key"):
            raise StudyError("未配置模型密钥。请填写 .env.local 并重载配置，或选择演示模式。", 503)
        factory = self.adapters.get(model.get("adapter"))
        if not factory:
            raise StudyError("模型适配器未注册。", 503)
        return factory(model)

    def _native(self, c):
        provider, effort = c['adapter'], c.get('effort','default')
        options = dict(model=c['model'], api_key=c['api_key'], base_url=c['base_url'],
                       max_tokens=c['output_tokens'], timeout=30, max_retries=0,
                       disable_streaming=c.get('stream') is False,
                       profile={'max_input_tokens':c['context_window'],'tool_calling':c.get('tools') is not False},
                       custom_get_token_ids=lambda text: range(len(text.encode('utf-8'))))
        if provider=='anthropic':
            from langchain_anthropic import ChatAnthropic as base
            if effort=='on':
                if c['output_tokens']<=1024:
                    raise StudyError('此模型开启思考需要大于 1024 的输出预留。')
                options['thinking'] = dict(type='enabled',budget_tokens=1024)
            elif effort=='off':
                options['thinking'] = dict(type='disabled')
            elif effort!='default':
                options['reasoning_effort'] = effort
                if 'opus-4-5' not in c['model']:
                    options['thinking'] = dict(type='adaptive')
        elif provider=='gemini':
            from langchain_google_genai import ChatGoogleGenerativeAI as base
            options['vertexai'] = False
            options['max_retries'] = 1
            if effort in ('off','on'):
                options['thinking_budget'] = 0 if effort=='off' else -1
            elif effort!='default':
                options['thinking_level'] = effort
        else:
            if provider=='openai':
                from langchain_openai import ChatOpenAI as base
            else:
                from .compatible_chat import CompatibleChat as base
            options.update(use_responses_api=bool(c.get('responses')),
                           stream_usage=c.get('usage') if c.get('usage') is not None else provider!='openai_compatible')
            if provider=='openai' and effort!='default':
                if options['use_responses_api']:
                    options['reasoning'] = {'effort':effort}
                else:
                    options['reasoning_effort'] = effort
            elif provider=='ark' and effort!='default':
                options['reasoning_effort'] = effort
            elif provider=='deepseek' and effort!='default':
                options['extra_body'] = {'thinking':{'type':'disabled' if effort=='off' else 'enabled'}}
                if effort in ('high','max'):
                    options['reasoning_effort'] = effort
            elif 'temperature' in c and provider!='openai':
                options['temperature'] = c['temperature']
        return measured(base,c,self.manager,self.store,self.normalize)(**options)


def schema_rejected(exc):
    if isinstance(exc, NotImplementedError):
        return True
    if getattr(exc,'status_code',None) not in (400,422):
        return False
    detail = str(getattr(exc,'body','')).lower()
    return any(key in detail for key in ('response_format','json_schema','structured_output')) and any(
        key in detail for key in ('not supported','unsupported','unknown parameter','不支持'))


async def create_model(gateway, config):
    # SDK import and TLS client initialization can otherwise stall unrelated SSE streams.
    if isinstance(gateway, RegisteredModelGateway):
        return await asyncio.to_thread(gateway.create, config)
    return gateway.create(config)


async def discover(config):
    import httpx
    if not config.get('api_key'):
        raise StudyError('请先保存 API Key。')
    provider, key = config['adapter'], config['api_key']
    base = config['base_url'].rstrip('/')
    headers = {'Authorization':'Bearer '+key}
    if provider=='anthropic':
        headers = {'x-api-key':key,'anthropic-version':'2023-06-01'}
        if not base.endswith('/v1'):
            base += '/v1'
    if provider=='gemini':
        headers = {'x-goog-api-key':key}
        if not base.endswith('/v1beta'):
            base += '/v1beta'
    try:
        async with asyncio.timeout(10), httpx.AsyncClient(follow_redirects=False) as client:
            response = await client.get(base+'/models',headers=headers)
            response.raise_for_status()
            body = response.json()
            rows = body.get('data') or body.get('models') or []
            models = [(m.get('name') if provider=='gemini' else m.get('id')) for m in rows]
            names = sorted({n.removeprefix('models/') for n in models if isinstance(n,str) and 0<len(n)<=200})
            if names:
                return names
    except Exception:
        pass
    raise StudyError('未能获取模型列表，接口可能不支持查询。可以手动填写模型 ID。',502)
