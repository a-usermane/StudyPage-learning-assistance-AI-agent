"""Composition root. start.cmd still launches backend.app:app."""
from contextlib import asynccontextmanager
import os
import tempfile
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from backend.config import ROOT, Settings
from backend.domain.models import StudyError
from backend.dp.database import SCHEMA_VERSION, initialize, SQLiteLibraryRepository
from backend.dp.files import LocalFileStore
from backend.dp.parsers import LocalDocumentParser
from backend.dp.demo import DemoAnswerProvider
from backend.service.library import LibraryService
from backend.api.routes import router
from backend.api.middleware import UploadBodyLimit

def create_app(data_dir=None, service=None, settings=None, learning=None, config_root=None, overview=None,
               profile_registry=None, model_gateway=None, study_plan=None, folder_access=None):
    settings = settings or Settings.load(data_dir)
    temp = settings.cache_dir / "tmp"
    temp.mkdir(parents=True, exist_ok=True)
    os.environ.update(TEMP=str(temp), TMP=str(temp))
    tempfile.tempdir = str(temp)

    @asynccontextmanager
    async def lifespan(application):
        if service is None:
            database = initialize(settings.data_dir)
            application.state.library = LibraryService(
                SQLiteLibraryRepository(database), LocalFileStore(settings.data_dir, settings.cache_dir / "uploads"),
                LocalDocumentParser(), DemoAnswerProvider(), settings.upload_limit)
        else:
            application.state.library = service
        from backend.dp.agent_config import LocalProfileRegistry
        from backend.dp.deferred_runtime import DeferredLearningRuntime
        from backend.dp.agent_storage import SQLiteAgentStore
        from backend.dp.mcp_tools import MCPConnections
        from backend.dp.model_diagnostics import LangChainDiagnostics
        from backend.dp.model_gateway import RegisteredModelGateway
        from backend.dp.overview_model import OverviewModelGenerator
        from backend.dp.overview_store import LocalOverviewStore
        from backend.dp.retrieval import SQLiteRetriever
        from backend.dp.study_plan_model import StudyPlanModel
        from backend.dp.study_plan_storage import SQLitePlanStore
        from backend.service.agent_settings import AgentSettingsService
        from backend.service.course_overview import CourseOverviewService
        from backend.service.learning import LearningService
        from backend.service.study_plan import StudyPlanService

        gateway = model_gateway if model_gateway is not None else RegisteredModelGateway()
        mcp = MCPConnections()
        registry = profile_registry if profile_registry is not None else LocalProfileRegistry(
            config_root or ROOT, adapters=gateway.adapters, extension_dir=settings.data_dir / "extensions",
        )
        from backend.dp.skill_imports import GitHubReader, local_import
        from backend.service.skills import SkillManagementService, MCPManagementService
        from backend.service.skill_imports import SkillImportService
        application.state.skills = SkillManagementService(registry)
        application.state.skill_imports = SkillImportService(
            application.state.skills, settings.cache_dir / "skill-imports", local_import, GitHubReader())
        application.state.mcp = MCPManagementService(registry, mcp)
        from backend.dp.plugin_packages import PackageReader, export_zip
        from backend.dp.plugin_security import inspect_server, crypt
        from backend.service.plugins import PluginManagementService, PluginImports, PluginPermissions
        mcp.registry = registry
        application.state.plugins = PluginManagementService(registry, export_zip)
        application.state.plugin_imports = PluginImports(application.state.plugins, PackageReader(),
                                                         settings.cache_dir / 'plugin-imports')
        application.state.plugin_permissions = PluginPermissions(registry, inspect_server, crypt)
        library = application.state.library
        folders = None
        if service is None:
            from backend.dp.folder_storage import FolderStore
            from backend.dp.windows_folder import WindowsFolderAccess
            from backend.service.folders import FolderService
            folders = FolderService(FolderStore(database), folder_access or WindowsFolderAccess((settings.data_dir, settings.cache_dir)),
                                    library.parser, settings.upload_limit)
        application.state.folders = folders
        from backend.service.run_manager import RunManager
        from backend.service.model_router import ModelRouter
        from backend.service.usage import measure
        from backend.dp.model_storage import ModelStore
        from backend.dp.model_gateway import discover
        manager = application.state.runs = RunManager()
        from backend.dp.model_messages import preview_budget
        application.state.budget = preview_budget
        application.state.models = None
        if getattr(getattr(library,'repository',None),'path',None):
            ledger = ModelStore(library.repository.path)
            application.state.models = ModelRouter(ledger,registry,manager)
            application.state.discover_models = discover
            if isinstance(gateway, RegisteredModelGateway):
                gateway.attach(manager,ledger,measure)
        if overview is None:
            overview_store = LocalOverviewStore(settings.data_dir, settings.cache_dir)
            overview_service = CourseOverviewService(library.repository, registry, overview_store,
                                                     OverviewModelGenerator(gateway, overview_store), folders=folders)
        else:
            overview_service = overview
        application.state.overview = overview_service
        plan_service = study_plan
        # A caller may supply isolated services for tests of other API surfaces.
        repository = getattr(library, 'repository', None)
        if plan_service is None and getattr(repository, 'path', None) is not None:
            plan_store = SQLitePlanStore(repository.path)
            plan_store.recover()
            plan_service = StudyPlanService(repository, plan_store, registry, StudyPlanModel(gateway), folders=folders)
        application.state.study_plan = plan_service

        application.state.warmup = None
        if learning is None:
            runtime = DeferredLearningRuntime(gateway, mcp, settings.data_dir / "db/checkpoints.db")
            if any(model.get("api_key") for model in registry.snapshot().models.values()):
                application.state.warmup = runtime.warmup
            repository = library.repository
            retriever = SQLiteRetriever(repository)
            retriever.rebuild()
            store = SQLiteAgentStore(repository.path)
            store.recover_interrupted()
            learning_service = LearningService(repository, registry, runtime, retriever, store, library.answers,
                                               overview_service.context, plan_service)
        else:
            learning_service = learning
        application.state.learning = learning_service
        for target in (learning_service, overview_service, plan_service):
            if isinstance(target,(LearningService,CourseOverviewService,StudyPlanService)):
                target.model_router = application.state.models
        application.state.agent_settings = AgentSettingsService(
            registry, LangChainDiagnostics(gateway), lambda: dict(mcp.states), lambda: learning_service.active_count,
        )
        try:
            yield
        finally:
            if plan_service is not None:
                await plan_service.close()
            await application.state.overview.close()
            await application.state.learning.close()

    application = FastAPI(title="课程书桌 · 本地演示", lifespan=lifespan)
    application.state.settings = settings
    application.state.schema_version = SCHEMA_VERSION
    application.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    application.add_middleware(UploadBodyLimit, limit=settings.upload_limit, temp_dir=temp)

    @application.exception_handler(StudyError)
    async def business_error(_, error):
        return JSONResponse({"detail": str(error)}, status_code=error.status)

    @application.middleware("http")
    async def local_only(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            allowed = {"http://127.0.0.1:8000", "http://localhost:8000", str(request.base_url).rstrip("/")}
            if origin and origin not in allowed:
                return JSONResponse({"detail": "仅接受本机页面发出的操作。"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; font-src 'self' data: blob:; worker-src 'self' blob:; "
            "connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'")
        response.headers["Cache-Control"] = "no-cache"
        return response

    application.include_router(router)
    from backend.api.folder_routes import router as folder_router
    application.include_router(folder_router)
    from backend.api.agent_routes import router as agent_router
    application.include_router(agent_router)
    from backend.api.model_routes import router as model_router
    application.include_router(model_router)
    from backend.api.extensions import router as extension_router
    application.include_router(extension_router)
    from backend.api.plugins import router as plugin_router
    application.include_router(plugin_router)
    from backend.api.overview_routes import router as overview_router
    application.include_router(overview_router)
    from backend.api.study_plan_routes import router as study_plan_router
    application.include_router(study_plan_router)
    application.mount("/static", StaticFiles(directory=ROOT / "frontend"), name="static")
    application.mount("/samples", StaticFiles(directory=ROOT / "samples", check_dir=False), name="samples")

    @application.get("/")
    def home():
        return FileResponse(ROOT / "frontend/index.html")

    return application

app = create_app()
