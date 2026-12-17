"""Capabilities are model-specific. Never guess a reasoning knob for an unknown ID."""
from urllib.parse import urlsplit

PROVIDERS = {
    'ark': ('火山方舟','https://ark.cn-beijing.volces.com/api/v3'),
    'deepseek': ('DeepSeek','https://api.deepseek.com'),
    'openai': ('OpenAI','https://api.openai.com/v1'),
    'anthropic': ('Anthropic','https://api.anthropic.com'),
    'gemini': ('Google Gemini','https://generativelanguage.googleapis.com'),
    'openai_compatible': ('OpenAI 兼容','')
}


def detect(config):
    adapter = config['adapter']
    if adapter == 'openai_compatible':
        host = urlsplit(config['base_url']).hostname
        if host and host.startswith('ark.') and host.endswith('.volces.com'):
            return 'ark'
        for provider, (_, base) in PROVIDERS.items():
            if base and urlsplit(base).hostname == host:
                return provider
    return adapter


def levels(provider, name):
    name = name.lower()
    standard = ['low','medium','high']
    if provider == 'ark' and 'seed-2' in name:
        return ['minimal',*standard]
    if provider == 'deepseek':
        if 'v4' in name:
            return ['off','high','max']
        if name == 'deepseek-chat':
            return ['off','on']
    if provider == 'openai':
        if name.startswith(('gpt-5.1','gpt-5.2','gpt-5.4','gpt-5.5')):
            return ['none',*standard]+([] if name.startswith('gpt-5.1') else ['xhigh'])
        if name.startswith(('o1','o3','o4','gpt-5')):
            return standard
    if provider == 'anthropic':
        if any(s in name for s in ('opus-4-6','opus-4-7','opus-4-8')):
            return [*standard,'max']
        if 'sonnet-4-6' in name or 'opus-4-5' in name:
            return standard
        if any(s in name for s in ('claude-3-7','claude-sonnet-4','claude-opus-4','haiku-4-5')):
            return ['off','on']
    if provider == 'gemini':
        if 'gemini-3' in name:
            return ['minimal',*standard] if 'flash' in name else standard if '3.1' in name else ['low','high']
        if 'gemini-2.5-flash' in name:
            return ['off','on']
    return []


def capability(provider, model):
    return dict(tools=model.get('tools'),stream=model.get('stream'),usage=model.get('usage'),
                structured=model.get('structured'),levels=levels(provider,model['model']),
                window=model['context_window'])
