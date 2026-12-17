"""Local-only model catalog, course choices and usage reports."""
import asyncio
from datetime import date
from typing import Literal
from urllib.parse import urlsplit
from fastapi import APIRouter, Request, Query
from pydantic import BaseModel, Field, SecretStr, model_validator
from backend.domain.models import StudyError
from backend.domain.model_catalog import PROVIDERS, levels
from backend.service.usage import aggregate

router = APIRouter(prefix='/api')


class Model(BaseModel):
    id: str = ''
    model: str = Field(min_length=1,max_length=200,pattern=r'^\S+$')
    context_window: int = Field(default=16384,ge=1024,le=10000000)
    context_budget: int = Field(default=16384,ge=1024)
    output_tokens: int = Field(default=2048,ge=128)
    tools: bool | None = None
    stream: bool | None = None
    usage: bool | None = None
    structured: bool | None = None
    responses: bool = False
    effort: str = 'default'
    currency: str = Field(default='CNY',pattern='^[A-Z]{3}$')
    prices: dict[Literal['input','output','cache_read','cache_write'],float] = Field(default_factory=dict)

    @model_validator(mode='after')
    def check(self):
        if self.context_budget>self.context_window or self.output_tokens*2>=self.context_budget:
            raise ValueError('invalid budget')
        if any(not 0<=n<=1e10 for n in self.prices.values()):
            raise ValueError('invalid price')
        return self


class Connection(BaseModel):
    name: str = Field(min_length=1,max_length=80)
    provider: str
    base_url: str = Field(max_length=512)
    api_key: SecretStr = SecretStr('')
    limit: int = Field(default=3,ge=1,le=32)
    models: list[Model] = Field(min_length=1,max_length=128)

    @model_validator(mode='after')
    def check(self):
        url = urlsplit(self.base_url)
        if (self.provider not in PROVIDERS or not url.hostname or url.username or url.password
                or url.query or url.fragment or url.scheme not in ('http','https')):
            raise ValueError('invalid provider or URL')
        return self


class Routes(BaseModel):
    main: str = ''
    translate: str = ''
    explain: str = ''
    selection_ask: str = ''
    limit: int = Field(default=3,ge=1,le=32)


class Choice(BaseModel):
    model_id: str
    effort: str | None = None


@router.get('/agent/connections')
def catalog(request: Request):
    return request.app.state.models.catalog()


@router.get('/agent/model-capabilities')
def capabilities(provider:str, model:str):
    return dict(levels=levels(provider,model))


@router.post('/agent/connections')
@router.put('/agent/connections/{key}')
async def save(request:Request, payload:Connection, key:str|None=None):
    if request.method=='POST':
        key = None
    ref = request.app.state.models.save_connection(payload.model_dump(exclude={'api_key'}),
                                                  payload.api_key.get_secret_value(),key)
    return dict(id=ref)


@router.delete('/agent/connections/{key}')
async def delete(key:str,request:Request):
    request.app.state.models.remove(key)
    return dict(ok=True)


def config(request,key,ref=None):
    service = request.app.state.models
    snap = service.registry.snapshot()
    conn = service.connections(snap).get(key)
    if not conn or (ref and not any(m['id']==ref for m in conn['models'])):
        raise StudyError('模型或连接不存在。',404)
    return service.resolve(ref or conn['models'][0]['id'],snap)


@router.get('/agent/connections/{key}/models')
async def discover(key:str,request:Request):
    return await request.app.state.discover_models(config(request,key))


@router.post('/agent/connections/{key}/test')
async def test(key:str,request:Request,payload:Choice):
    cfg = config(request,key,payload.model_id)
    try:
        async with asyncio.timeout(15):
            result = await request.app.state.agent_settings.diagnostics.check(cfg)
            request.app.state.models.probed(cfg,result)
            return result
    except TimeoutError:
        raise StudyError('测试连接超时。',504) from None
    except StudyError:
        raise
    except Exception:
        raise StudyError('无法连接，请检查接口、密钥和模型。',502) from None


@router.get('/agent/model-routes')
def routes(request:Request):
    return request.app.state.models.routes


@router.put('/agent/model-routes')
async def update_routes(payload:Routes,request:Request):
    request.app.state.models.set_routes(payload.model_dump())
    return payload


@router.get('/courses/{course_id}/model')
def preference(course_id:str,request:Request):
    request.app.state.library.repository.course(course_id)
    return request.app.state.models.preferences(course_id)


@router.put('/courses/{course_id}/model')
def choose(course_id:str,payload:Choice,request:Request):
    request.app.state.library.repository.course(course_id)
    return request.app.state.models.choose(course_id,payload.model_id,payload.effort)


@router.get('/usage/{report}')
def usage(request:Request,report:Literal['summary','trends','records'],course_id:str='',connection_id:str='',
          model:str='',action:str='',start:date|None=None,end:date|None=None,page:int=Query(1,ge=1,le=1000000)):
    filters = dict(course_id=course_id,connection_id=connection_id,model=model,action=action,start=start,end=end)
    rows = request.app.state.models.store.query(filters,page if report=='records' else None)
    if report=='records':
        data = list(rows)
        return dict(items=data[:50],more=len(data)>50)
    data = aggregate(rows)
    return data['summary'] if report=='summary' else data
