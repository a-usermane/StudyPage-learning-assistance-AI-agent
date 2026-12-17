"""Built-in and custom tool factories share one registry and permission check."""
from backend.domain.models import StudyError


def list_factory(context):
    from langchain_core.tools import tool

    @tool
    def list_documents() -> list[dict]:
        """List documents in the current course, including ids and page counts."""
        return context.tools.list_documents()
    return list_documents


def search_factory(context):
    from langchain_core.tools import tool

    @tool
    def search_documents(query: str, document_id: str | None = None, scope: str = "current") -> list[dict]:
        """Search the current file first. Use scope='course' if more evidence is needed and allowed."""
        return context.tools.search_documents(query, document_id, scope)
    return search_documents


def read_factory(context):
    from langchain_core.tools import tool

    @tool
    def read_pages(document_id: str, start: int, end: int | None = None) -> list[dict]:
        """Read up to 3 pages from an authorized document. Returned chunk ids can be cited."""
        return context.tools.read_pages(document_id, start, end)
    return read_pages


BUILTINS = {"list_documents": list_factory, "search_documents": search_factory, "read_pages": read_factory}


class ToolRegistry:
    def __init__(self):
        self.factories = dict(BUILTINS)

    def register(self, name, factory):
        if name in self.factories:
            raise StudyError("工具名称已注册。")
        self.factories[name] = factory

    def create(self, context):
        result = []
        for name in dict.fromkeys(context.profile.get("tools", [])):
            if name in self.factories and name in context.tools.allowed:
                instance = self.factories[name](context)
                if instance.name != name:
                    raise StudyError("工具名称与注册名称不一致。")
                result.append(instance)
        return result
